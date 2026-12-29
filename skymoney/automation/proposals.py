"""From tonight's best shares to trades that fit one account and its limits."""

from __future__ import annotations

import math
from datetime import date, datetime

from .. import config, scanner
from ..analysis import plan
from ..broker.costs import charges, weigh
from ..data import universe
from ..money import rupees
from . import market_days, store

LEAST_CASH = 2_000.0  # rupees. Below this the automation leaves an account alone
MODES = {"test": ("test",), "power": ("power",), "both": ("test", "power")}
NAMES = {"test": "TEST", "power": "real"}
DAY_UNTIL = "14:00"  # a same-day trade needs a few hours to work


def modes() -> tuple[str, ...]:
    return MODES[config.get("auto_mode")]


def day_mood() -> bool:
    return config.get("mood") == "intraday"


def until() -> str:
    """No new entries after this time."""
    return min(config.get("auto_until"), DAY_UNTIL) if day_mood() else config.get("auto_until")


def is_day(body: dict) -> bool:
    """A trade that is bought and sold on the same day."""
    return body.get("product") == "MIS"


def test_only(symbol: str, price: float, kind: str = "equity") -> str:
    """Why a share may never use real money in the automation, or "". This is a rule, not a
    setting: many such shares hit their daily limit, and then there is nobody to sell to."""
    return universe.risky(symbol, price) if kind == "equity" else ""


def real_no(body: dict, price: float) -> str:
    """Why this trade may not use real money, or "". Asked when it is suggested, and again
    just before it would be sent."""
    kind = body.get("kind", "equity")
    if body["side"] == "SELL" and not body.get("short"):
        return ""  # selling what you hold is always allowed
    if body.get("short"):
        return "Short sales lost money after costs in every test, so the automation makes them with TEST money only"
    if only := test_only(body["symbol"], price, kind):
        return f"{only}: the automation never uses real money for it"
    if kind == "mf":
        return "Zerodha's API cannot buy funds. For real money, buy this yourself in Coin"
    if kind == "bond":
        return "Bonds trade too little for automatic real orders. For real money, look at the gap between buyers and sellers and buy this yourself in Kite"
    if kind == "etf" and not config.get("auto_etf_real"):
        return "ETFs are set to TEST money only in Settings"
    return ""


def verb(p: dict) -> str:
    return "bought" if p["side"] == "BUY" else "sold short" if p["body"].get("short") else "sold"


def expiry(session: str, body: dict | None = None) -> float:
    last = config.get("auto_until")
    return market_days.at(date.fromisoformat(session), min(last, DAY_UNTIL) if body and is_day(body) else last).timestamp()


def fit(mode: str, picks: list[dict], acct: dict) -> tuple[list[dict], list[dict]]:
    """(trades, left out and why). Everything here is arithmetic on your own settings."""
    held, waiting = {h["symbol"]: h for h in acct["held"]}, set(acct["waiting"]) | set(acct.get("day", ()))
    places = config.get("max_open_positions") - len(held) - len(waiting - set(held))
    cash, room = acct["cash"], acct["total"] * config.get("auto_max_exposure") / 100 - (acct["total"] - acct["cash"])
    sectors: dict[str, int] = {}
    for h in held.values():
        sectors[h.get("sector") or "?"] = sectors.get(h.get("sector") or "?", 0) + 1
    out, left = [], []
    for c in picks:
        short, income = bool(c.get("short")), c["stop"] is None
        price, no = c["price"] if income else c["entry_high"], ""
        most = max(0.0, min(cash, room, config.get("power_max_order") if mode == "power" else cash))
        if income:  # no stop loss, so only the size of the position protects you
            size = _plain_size(c, price, acct["total"], most)
        elif short:  # the loss is largest from the lowest selling price, the money set aside from the highest
            size = plan.size(c["entry_low"], c["stop"], acct["total"], most, config.get("risk_per_trade_pct"), config.get("max_position_pct"), c["turnover"], "SELL")
            size["qty"] = min(size["qty"], int(min(most, acct["total"] * config.get("max_position_pct") / 100) // price))
        else:
            size = plan.size(price, c["stop"], acct["total"], most, config.get("risk_per_trade_pct"), config.get("max_position_pct"), c["turnover"])
        value = round(size["qty"] * price, 2)
        cost, ev = _cost(c, value, price), c["ev_pct"]
        if cost and ev is not None:
            ev = round(ev + cost["typical_pct"] - cost["pct"], 2)
        if c["symbol"] in held:
            no = "You already hold it"
        elif c["symbol"] in waiting:
            no = "It is already being traded today"
        elif mode == "power" and (why := real_no(c, min(c["price"], c.get("entry_low") or c["price"]))):
            no = why
        elif mode == "power" and is_day(c) and c["ev_pct"] <= 0:
            no = "After costs it is expected to lose, so it is not suggested for real money"
        elif len(out) >= config.get("auto_max_new"):
            no = f"Your limit is {config.get('auto_max_new')} new trades a day"
        elif len(out) >= places:
            no = f"Your limit is {config.get('max_open_positions')} positions at once"
        elif sectors.get(c["sector"], 0) >= config.get("auto_max_sector"):
            no = f"Enough of {c['sector'] or 'its sector'} already"
        elif size["qty"] <= 0 or size["qty"] < 1 and c.get("kind") != "mf":
            no = "One share costs more than your limits allow for a position" if cash >= price else "Not enough cash left for one share"
        elif cost["small"]:
            no = f"Too small to be worth it: {rupees(value)} would cost {rupees(cost['rupees'])}, {cost['pct']:.1f}%, to buy and sell. From about {rupees(cost['better_from'])} it would do"
        elif ev is not None and c["ev_pct"] > 0 >= ev:
            no = f"It pays for a larger trade, but not for one of {rupees(value)}, because costs take {cost['pct']:.1f}% of that"
        if no:
            left.append({"symbol": c["symbol"], "why": no})
            continue
        out.append({**c, "cost": cost, "ev_real": ev, "qty": size["qty"], "value": value, "at_risk": None if income else round(size["qty"] * (c["stop"] - c["entry_low"]), 2) if short else size["at_risk"],
                    "at_target": None if income else round(size["qty"] * (c["entry_low"] - c["target"] if short else c["target"] - price), 2), "limit": size["limit"],
                    "fees": round(charges(c.get("kind", "equity"), "SELL" if short else "BUY", c.get("product", "CNC"), value), 2)})
        cash, room = cash - 1.003 * value, room - value
        sectors[c["sector"]] = sectors.get(c["sector"], 0) + 1
    return out, left


def _plain_size(c: dict, price: float, total: float, most: float) -> dict:
    """Units of a bond or fund: your largest position, and for a bond at most 2% of a day's trading."""
    money = min(most, total * config.get("max_position_pct") / 100)
    if c.get("kind") != "mf":
        money = min(money, 0.02 * c["turnover"])
        return {"qty": int(money // price) if price > 0 else 0, "limit": "position", "at_risk": None}
    return {"qty": math.floor(1000 * money / price) / 1000 if price > 0 else 0, "limit": "position", "at_risk": None}


def _cost(c: dict, value: float, price: float) -> dict | None:
    """Costs of a trade of this exact size. The plan itself was made for a trade of 50,000 rupees."""
    if value <= 0:
        return None
    kind, product = c.get("kind", "equity"), c.get("product", "CNC")
    return {**weigh(kind, product, value, config.get("slippage_bps"), 100 * abs(c["target"] / price - 1) if c["target"] else None), "typical_pct": round(100 * scanner.cost_of(kind, product), 3)}


def sales(reviewed: list[dict], acct: dict) -> list[dict]:
    """Holdings the engine would now sell. Never more than you hold, and never a short sale."""
    held, out = {h["symbol"]: h for h in acct["held"]}, []
    for r in reviewed:
        h = held.get(r["symbol"])
        if r["verdict"] != "sell" or not h or h["symbol"] in acct["waiting"]:
            continue
        qty, atr = int(h.get("sellable", h["qty"])), r.get("atr") or 0.03 * r["price"]
        if qty < 1:
            continue
        out.append({"symbol": r["symbol"], "side": "SELL", "name": r["name"], "sector": h.get("sector", ""), "price": r["price"], "atr": round(atr, 2), "entry_low": plan.tick(r["price"] - 1.5 * atr, down=False), "entry_high": None,
                    "stop": None, "target": None, "period": None, "qty": qty, "value": round(qty * r["price"], 2), "fees": round(charges("equity", "SELL", "CNC", qty * r["price"]), 2), "avg": h["avg"],
                    "pnl_pct": round(100 * (r["price"] / h["avg"] - 1), 2) if h["avg"] else None, "buy": r.get("buy"), "sell": r.get("sell"), "health": r.get("health"), "news": (r.get("news") or {}).get("word"),
                    "reasons": [f"{r['why']}."], "risks": ["The price may recover after you sell"], "ai": {"status": "off"}})
    return out


def save(session: str, mode: str, bodies: list[dict]) -> dict[str, int]:
    """Store the trades. An earlier trade of the same night that did not come up again is withdrawn."""
    count = {"new": 0, "same": 0, "changed": 0, "kept": 0}
    now = {(b["symbol"], b["side"]) for b in bodies}
    for p in store.plans(session, *store.OPEN):
        if p["mode"] == mode and (p["symbol"], p["side"]) not in now:
            store.mark(p["id"], "skipped", "Newer research no longer suggests it")
    for b in bodies:
        count[store.propose(session, mode, b, expiry(session, b))[1]] += 1
    return count


def day_name(session: str) -> str:
    d = datetime.fromisoformat(session)
    return f"{d:%A} {d.day} {d:%B}"

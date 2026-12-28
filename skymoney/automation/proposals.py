"""From tonight's best shares to trades that fit one account and its limits."""

from __future__ import annotations

from datetime import date, datetime

from .. import config
from ..analysis import plan
from ..broker.costs import charges
from . import market_days, store

LEAST_CASH = 2_000.0  # rupees. Below this the automation leaves an account alone
MODES = {"test": ("test",), "power": ("power",), "both": ("test", "power")}
NAMES = {"test": "TEST", "power": "real"}


def modes() -> tuple[str, ...]:
    return MODES[config.get("auto_mode")]


def expiry(session: str) -> float:
    return market_days.at(date.fromisoformat(session), config.get("auto_until")).timestamp()


def fit(mode: str, picks: list[dict], acct: dict) -> tuple[list[dict], list[dict]]:
    """(trades, left out and why). Everything here is arithmetic on your own settings."""
    held, waiting = {h["symbol"]: h for h in acct["held"]}, set(acct["waiting"])
    places = config.get("max_open_positions") - len(held) - len(waiting - set(held))
    cash, room = acct["cash"], acct["total"] * config.get("auto_max_exposure") / 100 - (acct["total"] - acct["cash"])
    sectors: dict[str, int] = {}
    for h in held.values():
        sectors[h.get("sector") or "?"] = sectors.get(h.get("sector") or "?", 0) + 1
    out, left = [], []
    for c in picks:
        price, no = c["entry_high"], ""
        most = min(cash, room, config.get("power_max_order") if mode == "power" else cash)
        size = plan.size(price, c["stop"], acct["total"], max(0.0, most), config.get("risk_per_trade_pct"), config.get("max_position_pct"), c["turnover"])
        if c["symbol"] in held:
            no = "You already hold it"
        elif c["symbol"] in waiting:
            no = "An order for it is already waiting"
        elif len(out) >= config.get("auto_max_new"):
            no = f"Your limit is {config.get('auto_max_new')} new trades a day"
        elif len(out) >= places:
            no = f"Your limit is {config.get('max_open_positions')} positions at once"
        elif sectors.get(c["sector"], 0) >= config.get("auto_max_sector"):
            no = f"Enough {c['sector']} companies already"
        elif size["qty"] < 1:
            no = "One share costs more than your limits allow for a position" if cash >= price else "Not enough cash left for one share"
        if no:
            left.append({"symbol": c["symbol"], "why": no})
            continue
        value = round(size["qty"] * price, 2)
        out.append({**c, "qty": size["qty"], "value": value, "at_risk": size["at_risk"], "at_target": round(size["qty"] * (c["target"] - price), 2), "limit": size["limit"],
                    "fees": round(charges("equity", "BUY", "CNC", value), 2)})
        cash, room = cash - 1.003 * value, room - value
        sectors[c["sector"]] = sectors.get(c["sector"], 0) + 1
    return out, left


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
    until, now = expiry(session), {(b["symbol"], b["side"]) for b in bodies}
    for p in store.plans(session, *store.OPEN):
        if p["mode"] == mode and (p["symbol"], p["side"]) not in now:
            store.mark(p["id"], "skipped", "Newer research no longer suggests it")
    for b in bodies:
        count[store.propose(session, mode, b, until)[1]] += 1
    return count


def day_name(session: str) -> str:
    d = datetime.fromisoformat(session)
    return f"{d:%A} {d.day} {d:%B}"

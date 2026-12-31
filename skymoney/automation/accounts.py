"""The TEST and the real account, described the same way."""

from __future__ import annotations

from .. import db, holding
from ..broker import guard, kite, paper
from ..data import universe


def sectors() -> dict[str, str]:
    out: dict[str, str] = {}
    for seg in (*universe.SIZE, "etf"):
        try:
            out |= {r["symbol"]: r["sector"] for r in universe.members(seg)}
        except Exception:  # a list that cannot be read only makes the sector limit less exact
            continue
    return out


def read(mode: str, lookup) -> dict:
    """{cash, total, held, waiting, day}. `held` are delivery shares, `waiting` the symbols with an open order, `day` those in a same-day trade.
    Raises when Zerodha cannot be asked: an account that is not known is never guessed."""
    return _test(lookup) if mode == "test" else _real(lookup)


def _test(lookup) -> dict:
    a, tags = paper.summary(lookup), sectors()
    held = [{**{k: p[k] for k in ("symbol", "name", "kind", "product", "qty", "avg", "stop", "target", "plan", "price", "hit", "line")}, "sellable": p["qty"], "sector": tags.get(p["symbol"], "")}
            for p in a["positions"] if p["qty"] > 0 and p["product"] == "CNC"]
    waiting = [r["symbol"] for r in db.rows("SELECT DISTINCT symbol FROM orders WHERE status='PENDING'")]
    return {"cash": a["available"], "total": a["total"], "held": held, "waiting": waiting, "day": [p["symbol"] for p in a["positions"] if p["product"] == "MIS"]}


def _real(lookup) -> dict:
    book = kite.orders()  # before the holdings, so that a fill in between is seen at least once
    cash, tags = kite.funds()["available"], sectors()
    exits = {kite.plain_symbol(g["symbol"]): g["triggers"] for g in kite.gtts() if g["status"] == "active" and g["type"] == "two-leg"}
    plans = {r["symbol"]: r for r in db.rows("SELECT * FROM live_plans")}
    held: dict[str, dict] = {}
    for h in [*kite.holdings(), *(p for p in kite.positions() if p["qty"] > 0 and p["product"] == "CNC")]:
        s, item, kept = h["symbol"], lookup(h["symbol"]) or {}, plans.get(h["symbol"])
        if s in held:
            held[s]["qty"] += h["qty"]
            held[s]["sellable"] += h.get("sellable", h["qty"])
            continue
        stop, target = exits.get(s, (None, None))
        held[s] = {"symbol": s, "name": item.get("name", s), "kind": item.get("kind", ""), "product": "CNC", "qty": h["qty"], "avg": h["avg"] or h["price"], "stop": stop, "target": target,
                   "plan": holding.describe(kept["body"], kept["at"]) if kept else None, "price": h["price"], "sellable": h.get("sellable", h["qty"]), "sector": tags.get(s, "")}
    waiting = sorted({kite.plain_symbol(o["tradingsymbol"]) for o in book if o["status"] not in guard.FINAL})
    return {"cash": cash, "total": cash + sum(h["price"] * h["qty"] for h in held.values()), "held": list(held.values()), "waiting": waiting, "day": sorted(kite.plain_symbol(s) for s, n in kite.intraday().items() if n)}

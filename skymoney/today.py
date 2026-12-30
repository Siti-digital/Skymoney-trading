"""The day's profit or loss of each account: what it is worth now, against the close before.

It belongs to a trading day. On weekends, on holidays and before 9:15 it is still that of the
last trading day. Shares you held overnight count from the previous close, shares you bought
during the day from your buying price, and shares you sold up to your selling price.
"""

from __future__ import annotations

import logging
import math
import time
from collections import defaultdict
from datetime import date

from . import clock, db
from .automation import market_days
from .broker import kite
from .data import feeds, universe

log = logging.getLogger("skymoney")


def _before(item: dict | None, q, price: float, day: date) -> float:
    """The close before `day`. NSE's own figure when its file for that day is out."""
    if not item:
        return price
    try:
        filed = date.fromisoformat(universe.latest_bhav()["day"])
    except Exception:  # no list can be read: the feed's own figure has to do
        filed = None
    if filed == day and item.get("prev"):
        return item["prev"]
    if q and q.prev_close and clock.day_of(q.ts) == day:
        return q.prev_close
    if item["kind"] != "mf" and filed and filed < day and not q:
        return item["close"]
    return price  # it has not traded that day, or it is a fund, whose official price has no day before it here


def test(account: dict, lookup) -> dict:
    """For the TEST account, charges included. `account` is paper.summary(); each of its
    positions gets a `day_pnl`."""
    day = market_days.newest(clock.now())
    filled = db.rows("SELECT * FROM orders WHERE status='FILLED' AND done>=?", (market_days.at(day, "00:00").timestamp(),))
    bought, paid, fees = defaultdict(float), defaultdict(float), defaultdict(float)
    for o in filled:
        sign = 1 if o["side"] == "BUY" else -1
        bought[o["symbol"]] += sign * o["qty"]
        paid[o["symbol"]] += sign * o["qty"] * o["fill"]
        fees[o["symbol"]] += o["fees"] or 0
    held = {p["symbol"]: p for p in account["positions"]}
    items = {s: lookup(s) for s in {*held, *bought}}
    live, total = feeds.quotes([i for i in items.values() if i and i["kind"] not in ("mf", "bond")]), 0.0
    for s, item in items.items():
        q, now = live.get(s), held[s]["qty"] if s in held else 0.0
        price = held[s]["price"] if s in held else q.price if q else item["close"] if item else 0.0
        start = now - bought[s]
        pnl = now * price - paid[s] - fees[s] - (start * _before(item, q, price, day) if abs(start) > 1e-6 else 0.0)
        if s in held:
            held[s]["day_pnl"] = pnl
        total += pnl
    return _said(day, total, account["total"] - total)


def power(account: dict) -> dict:
    """For Zerodha, before charges. Once a day is over its result is kept, because Zerodha
    clears the day's trades overnight."""
    now = clock.now()
    day, kept = market_days.newest(now), db.cache_get("day_pnl", math.inf) or {}
    if day != now.date() and kept.get("day") == day.isoformat() and kept["at"] >= market_days.at(day, "15:30").timestamp():
        return _said(day, kept["pnl"], kept["base"])
    pnl = kite.day_profit()
    out = _said(day, pnl, account["total"] - pnl)
    if day == now.date():
        db.cache_put("day_pnl", {"day": day.isoformat(), "at": time.time(), "pnl": pnl, "base": out["base"]})
    return out


def _said(day: date, pnl: float, base: float) -> dict:
    return {"day": day.isoformat(), "today": day == clock.now().date(), "pnl": pnl, "base": base, "pct": 100 * pnl / base if base > 0 else 0.0}

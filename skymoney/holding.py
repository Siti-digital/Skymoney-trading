"""How long a position was meant to be held, and how much of that has passed."""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

import numpy as np

from . import clock, db
from .analysis import locks, plan, trailing
from .data import watch
from .data.prices import INDEX


def clean(x) -> dict | None:
    """The plan behind an order, as the screen sends it. Unknown periods are dropped."""
    if not isinstance(x, dict) or x.get("period") not in plan.EVERY:
        return None
    chance = x.get("p_target")
    good = isinstance(chance, (int, float)) and not isinstance(chance, bool) and math.isfinite(chance) and 0 <= chance <= 1
    return {"period": x["period"], "advised": x["advised"] if x.get("advised") in plan.EVERY else None, "p_target": round(float(chance), 3) if good else None}


TOLD = "lock_told"


def locked(held: dict[str, tuple[float, str]], quotes: dict, ring) -> int:
    """Ring once a day for every share you hold that stands at a daily limit it could not be
    closed at. `held` is {symbol: (quantity, "TEST" or "Real")}. It only warns: nothing is
    ever sold or cancelled because of it."""
    told, count = db.cache_get(TOLD, 5 * 86400) or {}, 0
    for symbol, (qty, money) in held.items():
        q = quotes.get(symbol)
        way = locks.now(q, watch.band(symbol)) if q else ""
        if way != ("up" if qty < 0 else "down"):
            continue
        day = clock.day_of(q.ts).isoformat()
        if (clock.now().date() - clock.day_of(q.ts)).days > 4 or told.get(f"{money}:{symbol}") == day:
            continue
        told[f"{money}:{symbol}"], count = day, count + 1
        ring(f"{money}: {symbol} is locked at its {'upper' if qty < 0 else 'lower'} daily limit",
             "You sold it short, and hardly anybody sells it now, so it may not be bought back today. That can end in an auction at a bad price. Look at it in Kite" if qty < 0 else
             "Many sell it and hardly anybody buys, so a sale may not go through and your stop loss may not help. More falls may follow on the next days. Skymoney does nothing by itself because of this")
    if count:
        db.cache_put(TOLD, told)
    return count


def sessions_since(ts: float, until: float | None = None) -> int:
    """Trading days completed or running since the day of `ts`, up to today or the day of `until`."""
    start, today = datetime.fromtimestamp(ts, clock.IST).date(), clock.day_of(until) if until else clock.now().date()
    found = db.hist_get(INDEX, 0)  # NIFTY's own days leave out holidays
    days = [date.fromordinal(int(d)) for d in found[0]] if found is not None else []
    # Days since that history was saved are counted as weekdays.
    begin = max(start, days[-1] if days else start) + timedelta(days=1)
    return sum(start < d <= today for d in days) + (int(np.busday_count(begin, today + timedelta(days=1))) if begin <= today else 0)


def early(pos: dict, at: float) -> bool:
    """Whether `at` is still in the first half of the time a TEST position was meant to be held.
    Without a holding period nobody can say, so then it is not."""
    if pos["product"] == "MIS":
        opened = datetime.fromtimestamp(pos["opened"], clock.IST)
        return trailing.early(at - pos["opened"], datetime.combine(opened.date(), clock.INTRADAY_EXIT, clock.IST).timestamp() - pos["opened"])
    p = json.loads(pos["plan"]) if pos["plan"] else {}
    return p.get("period") in plan.EVERY and trailing.early(sessions_since(p.get("start") or pos["opened"], at), plan.EVERY[p["period"]].days)


def describe(body: str | dict | None, opened: float) -> dict | None:
    """What the portfolio shows: the period chosen, the one advised, and days gone and left."""
    p = json.loads(body) if isinstance(body, str) else body
    if not p or p.get("period") not in plan.EVERY:
        return None
    style, start = plan.EVERY[p["period"]], p.get("start") or opened
    gone = sessions_since(start)
    advised = plan.EVERY.get(p.get("advised") or "")
    return {"period": style.key, "label": style.label, "days": style.days, "passed": gone, "left": max(0, style.days - gone), "over": gone >= style.days,
            "advised": advised.key if advised else None, "advised_label": advised.label if advised else None, "p_target": p.get("p_target"),
            "restarted": bool(p.get("start")), "held": sessions_since(opened)}

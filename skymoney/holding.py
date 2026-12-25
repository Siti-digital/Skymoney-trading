"""How long a position was meant to be held, and how much of that has passed."""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

import numpy as np

from . import clock, db
from .analysis import plan
from .data.prices import INDEX


def clean(x) -> dict | None:
    """The plan behind an order, as the screen sends it. Unknown periods are dropped."""
    if not isinstance(x, dict) or x.get("period") not in plan.EVERY:
        return None
    chance = x.get("p_target")
    good = isinstance(chance, (int, float)) and not isinstance(chance, bool) and math.isfinite(chance) and 0 <= chance <= 1
    return {"period": x["period"], "advised": x["advised"] if x.get("advised") in plan.EVERY else None, "p_target": round(float(chance), 3) if good else None}


def sessions_since(ts: float) -> int:
    """Trading days completed or running since the day of `ts`."""
    start, today = datetime.fromtimestamp(ts, clock.IST).date(), clock.now().date()
    found = db.hist_get(INDEX, 0)  # NIFTY's own days leave out holidays
    days = [date.fromordinal(int(d)) for d in found[0]] if found is not None else []
    # Days since that history was saved are counted as weekdays.
    begin = max(start, days[-1] if days else start) + timedelta(days=1)
    return sum(start < d <= today for d in days) + (int(np.busday_count(begin, today + timedelta(days=1))) if begin <= today else 0)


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

"""Which days NSE trades. Upstox publishes the year's holidays without any sign-in; the
lists below, from NSE's own circulars, stand in until that arrives. As a last guard,
nothing is ever sent unless NIFTY itself has traded that day."""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import date, datetime, time, timedelta

from .. import clock, db
from ..net import get

log = logging.getLogger("skymoney")
# Weekday holidays of 2027, NSE circular CMTR/78111 of 22 December 2026.
BUILT_IN = {2027: ("2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14", "2027-04-15", "2027-04-19", "2027-05-17", "2027-06-16", "2027-10-29")}
DAY = re.compile(r"^\d{4}-\d\d-\d\d$")


def _key(year: int) -> str:
    return f"nse_holidays:{year}"


def _closed(entry: dict) -> bool:
    """A full-day holiday for NSE shares. A short evening session (Muhurat) is not a day to trade plans on."""
    if entry.get("holiday_type") == "SETTLEMENT_HOLIDAY":
        return False
    if "NSE" in (entry.get("closed_exchanges") or []):
        return True
    for x in entry.get("open_exchanges") or []:
        if x.get("exchange") == "NSE":
            a, b = (datetime.fromtimestamp(float(x[k]) / 1000, clock.IST).time() for k in ("start_time", "end_time"))
            return a > clock.OPEN or b < clock.CLOSE
    return False


def refresh() -> bool:
    """Fetch this year's list once a week. False when it could not be read."""
    year = clock.now().year
    if db.cache_get(_key(year), 7 * 86400) is not None:
        return True
    try:
        found = json.loads(get("https://api.upstox.com/v2/market/holidays", timeout=15, headers={"Accept": "application/json"})).get("data")
        if not isinstance(found, list) or len(found) < 5:
            raise ValueError("too short to be a year's list")
        years: dict[int, list[str]] = {}
        for entry in found:
            if isinstance(entry, dict) and DAY.match(str(entry.get("date"))) and _closed(entry):
                years.setdefault(int(entry["date"][:4]), []).append(entry["date"])
        for y, days in years.items():
            if len(days) >= 5:
                db.cache_put(_key(y), sorted(days))
        return year in years
    except Exception as exc:
        log.warning("NSE holidays: %s", type(exc).__name__)
        return False


def holidays(year: int) -> tuple[str, ...] | None:
    """Weekday holidays of a year, or None when no list is known."""
    found = db.cache_get(_key(year), math.inf)
    return tuple(found) if found else BUILT_IN.get(year)


def is_session(day: date) -> bool:
    return day.weekday() < 5 and day.isoformat() not in (holidays(day.year) or ())


def next_session(at: datetime | None = None) -> date:
    """The next trading day that has not opened yet: today, before 9:15."""
    at = at or clock.now()
    day = at.date() if at.time() < clock.OPEN else at.date() + timedelta(days=1)
    while not is_session(day):
        day += timedelta(days=1)
    return day


def newest(at: datetime) -> date:
    """The trading day that is on, or the last one: before 9:15 it is still the day before."""
    today = at.date()
    return today if is_session(today) and at.time() >= clock.OPEN else session_before(today)


def session_before(day: date) -> date:
    day -= timedelta(days=1)
    while not is_session(day):
        day -= timedelta(days=1)
    return day


def at(day: date, text: str) -> datetime:
    """That day at "HH:MM"."""
    return datetime.combine(day, time.fromisoformat(text), clock.IST)

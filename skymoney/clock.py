"""Indian market time. IST has no daylight saving, so a fixed offset is exact."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")
OPEN = time(9, 15)
CLOSE = time(15, 30)
INTRADAY_EXIT = time(15, 15)


def now() -> datetime:
    return datetime.now(IST)


def day_of(ts: float) -> date:
    return datetime.fromtimestamp(ts, IST).date()


def is_session_time(at: datetime | None = None) -> bool:
    """Weekday between 9:15 and 15:30. Exchange holidays are caught separately:
    nothing ever fills unless the feed shows a trade stamped after the order."""
    at = at or now()
    return at.weekday() < 5 and OPEN <= at.time() < CLOSE


def previous_weekday(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def last_close_time(at: datetime | None = None) -> datetime:
    """The most recent moment at which end-of-day data should be complete."""
    at = at or now()
    day = at.date()
    settled = time(16, 15)
    if day.weekday() >= 5 or at.time() < settled:
        day = previous_weekday(day)
    return datetime.combine(day, settled, IST)


def status(at: datetime | None = None) -> str:
    at = at or now()
    if at.weekday() >= 5:
        return "Closed"
    if time(9, 0) <= at.time() < OPEN:
        return "Pre-open"
    if OPEN <= at.time() < CLOSE:
        return "Open"
    return "Closed"

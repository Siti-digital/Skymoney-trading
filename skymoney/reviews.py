"""What Reanalyze said about your holdings, kept so that you can read it again.

An answer holds until 9 am of the next trading day, so one from Friday evening is there all
weekend. On a day without trading, prices do not move but news still comes out, so then you
are reminded to reanalyze, which reads the news about each holding again.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta

from . import clock, db
from .automation import market_days

ENDS = "09:00"


def until(at: float) -> datetime:
    """When an answer given at this moment stops counting."""
    t = datetime.fromtimestamp(at, clock.IST)
    day = t.date()
    while not market_days.is_session(day) or market_days.at(day, ENDS) <= t:
        day += timedelta(days=1)
    return market_days.at(day, ENDS)


def _key(mode: str) -> str:
    return f"review:{mode}"


def keep(mode: str, rows: list[dict], at: float | None = None) -> None:
    """A new answer replaces the older one about the same share. The others stay."""
    at = at or time.time()
    db.cache_put(_key(mode), [*({**r, "at": at} for r in rows), *(r for r in load(mode) if r["symbol"] not in {x["symbol"] for x in rows})])


def load(mode: str) -> list[dict]:
    now = clock.now()
    return [r for r in db.cache_get(_key(mode), math.inf) or [] if now < until(r["at"])]


def forget(mode: str) -> None:
    db.cache_put(_key(mode), [])


def day_off() -> bool:
    return not market_days.is_session(clock.now().date())


def due(mode: str, symbols: set[str]) -> list[str]:
    """On a day without trading: the holdings whose news was not read today."""
    read = {r["symbol"] for r in load(mode) if clock.day_of(r["at"]) == clock.now().date()}
    return sorted(symbols - read) if day_off() else []


def view(mode: str, held: list[dict]) -> dict:
    """For the Portfolio page: the answers about what you still hold, and the reminder."""
    names = {h["symbol"] for h in held}
    rows = [r for r in load(mode) if r["symbol"] in names]
    checked = {h["symbol"] for h in held if h.get("kind", "equity") in ("equity", "etf") and h.get("product") != "MIS"}
    return {"rows": rows, "until": min((until(r["at"]).timestamp() for r in rows), default=None), "due": due(mode, checked)}

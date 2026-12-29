"""NSE's own word on a share: how far it may move in a day, and whether it is under special watch.

Two public files, both new every trading day:
  REG1_INDddmmyy.csv   the surveillance lists (GSM, long and short term ASM, ESM) with the stage
  sec_list.csv         the daily price band of every share: 2, 5, 10, 20 or none
When a file cannot be read or is old, this says so. Nothing is guessed from an old list.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date

from .. import clock, db
from ..net import NetError, get
from . import universe

log = logging.getLogger("skymoney")
OLD = 6  # days. A list older than this is not used
_LISTS = (("GSM", "GSM", "Graded Surveillance (GSM)"), ("Long Term ASM", "ASM", "Long-term Additional Surveillance (ASM)"), ("Short Term ASM", "ASM short", "Short-term Additional Surveillance (ASM)"), ("ESM", "ESM", "Enhanced Surveillance for small companies (ESM)"))
_kept: dict[str, tuple[float, dict]] = {}
_busy = threading.Lock()


def _stage(text: str) -> int | None:
    """NSE writes 100 for "not on this list"."""
    return int(text) if text.isdigit() and int(text) < 100 else None


def _read_lists() -> dict:
    at = clock.last_close_time().date()
    for _ in range(5):
        try:
            rows = universe._csv(get(f"https://nsearchives.nseindia.com/content/cm/REG1_IND{at:%d%m%y}.csv", retries=1))
        except NetError as exc:
            if exc.status not in (403, 404):
                raise
            at = clock.previous_weekday(at)
            continue
        if len(rows) < 1000:
            raise ValueError("The surveillance file is too short")
        heads = {short: next(k for k in rows[0] if (k == mark if mark in ("GSM", "ESM") else f"({mark})" in k)) for mark, short, _ in _LISTS}
        found = {r["Symbol"]: marks for r in rows if (marks := {short: s for short, k in heads.items() if (s := _stage(r[k])) is not None})}
        return {"day": at.isoformat(), "rows": found}
    raise ValueError("No surveillance file was found")


def _read_bands() -> dict:
    rows = universe._csv(get("https://nsearchives.nseindia.com/content/equities/sec_list.csv", retries=1))
    found = {}
    for r in rows:
        if r.get("Series") in ("EQ", "BE", "BZ"):
            found[r["Symbol"]] = float(r["Band"]) if r["Band"].replace(".", "", 1).isdigit() else 0.0  # 0: shares with futures have no fixed limit
    if len(found) < 1000:
        raise ValueError("The list of price bands is too short")
    return {"day": clock.now().date().isoformat(), "rows": found}


def _get(name: str, build) -> dict:
    """From memory, then the database, then NSE. After a failure NSE is asked again in 30 minutes."""
    hit = _kept.get(name)
    if hit and time.monotonic() - hit[0] < 1800:
        return hit[1]
    with _busy:
        hit = _kept.get(name)
        if hit and time.monotonic() - hit[0] < 1800:
            return hit[1]
        try:
            found = universe._cached(f"watch:{name}", 8, build)
        except Exception as exc:  # it helps, but nothing may stop without it
            log.warning("NSE's %s list: %s", name, type(exc).__name__)
            found = {"day": "", "rows": {}}
        _kept[name] = (time.monotonic(), found)
        return found


def _usable(found: dict) -> bool:
    return bool(found["rows"]) and (clock.now().date() - date.fromisoformat(found["day"])).days <= OLD


def lists() -> dict:
    return _get("lists", _read_lists)


def band(symbol: str) -> float | None:
    """The daily limit in %, 0 when there is none, or None when it is not known."""
    found = _get("bands", _read_bands)
    return found["rows"].get(symbol) if _usable(found) else None


def of(symbol: str, series: str = "EQ") -> dict:
    """{lists, band, same_day, day, problem}. `same_day` is False when the share may not be
    bought and sold on one day: never for trade-to-trade shares, and Zerodha blocks it for
    shares on the watch lists. The one exception is stage 1 of the short-term list for shares
    with futures."""
    found, limit = lists(), band(symbol)
    if not _usable(found):
        why = f"NSE's watch list is from {found['day']}, too old to use" if found["day"] else "NSE's watch list could not be read"
        return {"lists": [], "band": limit, "same_day": series == "EQ", "day": found["day"], "problem": f"{why}. Look on NSE's page whether this share is under special watch"}
    marks = found["rows"].get(symbol, {})
    mild = set(marks) == {"ASM short"} and marks["ASM short"] == 1 and limit == 0
    return {"lists": [{"key": short, "name": label, "stage": marks[short]} for _, short, label in _LISTS if short in marks], "band": limit,
            "same_day": series == "EQ" and (not marks or mild), "day": found["day"], "problem": ""}


def words(w: dict) -> str:
    """One warning for the screen, or ""."""
    if not w["lists"]:
        return ""
    named = " and ".join(f"{x['name']}, stage {x['stage']}" for x in w["lists"])
    out = f"NSE keeps this share under special watch: {named}, as of {date.fromisoformat(w['day']):%d %B}. The full price is needed to buy it"
    if not w["same_day"]:
        out += ", and Zerodha does not allow same-day trades in it"
    if w["band"]:
        out += f". It may move at most {w['band']:g}% a day"
    return out + ". Higher stages bring smaller daily limits, so it can be hard to sell"

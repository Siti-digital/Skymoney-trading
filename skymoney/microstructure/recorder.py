"""Remembers what is usual for a share's order book.

Only shares someone looks at, or that the automation is about to trade, are recorded:
one short line a minute, kept for two weeks, then one line a day. That is enough to say
"the gap is twice its usual size" without filling the disk.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime

from .. import clock, db
from . import features

log = logging.getLogger("skymoney")
MOST = 40  # shares recorded at once
KEEP = 90.0  # seconds a share is recorded after the last interest in it
MINUTES, DAYS = 14 * 86400, 400 * 86400
_lock = threading.Lock()
_wanted: dict[str, float] = {}
_last: dict[str, tuple] = {}  # symbol: (book time, levels, its measures, the measures before)
_minute: dict[str, tuple[int, list[dict]]] = {}
_usual: dict[str, tuple[float, dict]] = {}
_pruned = 0.0


def want(symbol: str) -> None:
    """Record this share for the next minute and a half."""
    now = time.monotonic()
    with _lock:
        for s in [s for s, until in _wanted.items() if until < now]:
            del _wanted[s]
        if symbol in _wanted or len(_wanted) < MOST:
            _wanted[symbol] = now + KEEP


def reset() -> None:
    with _lock:
        for x in (_wanted, _last, _minute, _usual):
            x.clear()


def see(symbol: str, q) -> dict | None:
    """Take in one picture. Repeats, and pictures older than the last one, are ignored."""
    if _wanted.get(symbol, 0) < time.monotonic() or features.problem(q, time.time()):
        return None
    at, levels = q.book_ts or q.got, (tuple(map(tuple, q.bids[:5])), tuple(map(tuple, q.asks[:5])))
    full = None
    with _lock:
        old = _last.get(symbol)
        if old and (at < old[0] or levels == old[1]):
            return None
        m = features.measure(q)
        _last[symbol] = (at, levels, m, old[2] if old and at - old[0] < 60 else None)
        minute = int(at // 60)
        had = _minute.get(symbol)
        if had and had[0] != minute:
            full = had
        _minute[symbol] = (minute, [*(had[1] if had and had[0] == minute else []), m][-600:])
    if full and clock.is_session_time(datetime.fromtimestamp(full[0] * 60, clock.IST)):
        _write(symbol, *full)
    return m


def _middle(xs: list[float], part: float = 0.5) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(part * len(xs)))]


def _write(symbol: str, minute: int, seen: list[dict]) -> None:
    line = (symbol, minute * 60, len(seen), round(_middle([m["spread_bps"] for m in seen]), 2), round(max(m["spread_bps"] for m in seen), 2), round(sum(m["lean_five"] for m in seen) / len(seen), 3),
            round(_middle([min(m["bid_value"], m["ask_value"]) for m in seen])), round(seen[-1]["mid"], 3))
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO book_minutes VALUES(?,?,?,?,?,?,?,?)", line)


def usual(symbol: str) -> dict:
    """The typical gap and size of this share's book over the past two weeks."""
    kept = _usual.get(symbol)
    if kept and time.monotonic() - kept[0] < 60:
        return kept[1]
    found = db.rows("SELECT spread, depth FROM book_minutes WHERE symbol=? AND at>=?", (symbol, time.time() - MINUTES))
    spreads, out = [r["spread"] for r in found], {"n": len(found), "spread": 0.0, "spread_high": 0.0, "depth": 0.0, "spreads": []}
    if found:
        out |= {"spread": _middle(spreads), "spread_high": _middle(spreads, 0.9), "depth": _middle([r["depth"] for r in found]), "spreads": spreads}
    _usual[symbol] = (time.monotonic(), out)
    return out


def view(symbol: str, q, qty: float | None = None) -> dict:
    """Everything the panel shows. `ok` is false when the book cannot be used, and `why` says so."""
    want(symbol)
    why = features.problem(q, time.time())
    if why and not clock.is_session_time():
        why = "The order book shows while the market is open, from 9:15 am to 3:30 pm"
    out = {"ok": not why, "why": why, "at": q.book_ts or q.got if q else 0, "bids": [x[:2] for x in q.bids[:5]] if q else [], "asks": [x[:2] for x in q.asks[:5]] if q else []}
    if why:
        return out
    see(symbol, q)
    m, normal, last = features.measure(q), usual(symbol), _last.get(symbol)
    moved = features.change(m, last[3] if last else None)
    out |= {**{k: v for k, v in m.items() if k not in ("bids", "asks")}, "bids_total": m["bids"], "asks_total": m["asks"], "usual": {k: normal[k] for k in ("n", "spread", "depth")}, "rank": features.rank(m["spread_bps"], normal["spreads"]), "moved": moved, "notes": features.notes(m, normal, moved)}
    if qty:
        out["buy"], out["sell"] = features.walk(q.asks, qty), features.walk(q.bids, qty)
    return out


def five(symbol: str, day: str | None = None) -> list[list[float]]:
    """Today's gap in blocks of five minutes: [[start, middle gap in basis points], ...]."""
    start = (datetime.fromisoformat(day).replace(tzinfo=clock.IST) if day else clock.now().replace(hour=0, minute=0, second=0, microsecond=0)).timestamp()
    blocks: dict[int, list[float]] = {}
    for r in db.rows("SELECT at, spread FROM book_minutes WHERE symbol=? AND at>=? AND at<? ORDER BY at", (symbol, start, start + 86400)):
        blocks.setdefault(int(r["at"] // 300) * 300, []).append(r["spread"])
    return [[at, round(_middle(xs), 2)] for at, xs in blocks.items()]


def tidy(now: float | None = None) -> None:
    """Once a day: one line for each finished day, then drop the old minutes."""
    global _pruned
    now = now or time.time()
    if now - _pruned < 86400:
        return
    _pruned = now
    today = datetime.fromtimestamp(now, clock.IST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    days: dict[tuple[str, str], list[dict]] = {}
    for r in db.rows("SELECT * FROM book_minutes WHERE at<? AND at>=?", (today, today - 3 * 86400)):
        days.setdefault((r["symbol"], datetime.fromtimestamp(r["at"], clock.IST).date().isoformat()), []).append(r)
    with db.tx() as c:
        c.executemany("INSERT OR REPLACE INTO book_days VALUES(?,?,?,?,?,?)", [(s, d, len(rs), _middle([r["spread"] for r in rs]), _middle([r["spread"] for r in rs], 0.9), _middle([r["depth"] for r in rs])) for (s, d), rs in days.items()])
        c.execute("DELETE FROM book_minutes WHERE at<?", (now - MINUTES,))
        c.execute("DELETE FROM book_days WHERE day<?", (datetime.fromtimestamp(now - DAYS, clock.IST).date().isoformat(),))


def cost(side: str, price: float, mid: float) -> float | None:
    """What a fill cost against the middle price seen just before the order was sent, in
    basis points. Above zero is worse. Only what was known at that moment is used."""
    if not (mid and price and math.isfinite(mid) and math.isfinite(price)):
        return None
    return round((1 if side == "BUY" else -1) * 1e4 * (price / mid - 1), 1)

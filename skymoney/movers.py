"""Top Performers: the shares that rose and fell most today and the day before.

A background loop keeps today's list fresh during market hours, as often as you
choose. Upstox allows 2,000 requests in 30 minutes, so fast refreshes follow the
480 biggest movers in one request and look at the whole market once a minute.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime

from . import clock, config, db
from .data import feeds, indices, prices, universe

log = logging.getLogger("skymoney")
FLOOR = 2e7  # rupees traded in a day. Below this a big move is often one small trade
MOST = 20
SHORTLIST = 480
SWEEP = 60.0  # seconds between looks at the whole market when refreshing faster than that
WATCHED = 20.0  # the page counts as open for this long after it last asked

board: dict = {"at": 0.0, "live": False, "today": None, "before": None, "note": "", "error": ""}
_lock = threading.Lock()
_swept, _asked, _short = 0.0, 0.0, []


def _true_move(symbol: str, day: str, move: float) -> float | None:
    """A share split looks like a crash in the exchange file. Check big moves against adjusted prices."""
    if abs(move) <= 20.5:
        return move
    f = prices.load([symbol]).get(symbol)
    if f is None or date.fromisoformat(day) not in set(f.index.date) or len(f) < 2:
        return None
    at = list(f.index.date).index(date.fromisoformat(day))
    return 100 * (float(f["close"].iloc[at]) / float(f["close"].iloc[at - 1]) - 1) if at else None


def _rank(rows: list[dict]) -> dict:
    up, down = sorted(rows, key=lambda r: -r["day"]), sorted(rows, key=lambda r: r["day"])
    return {"up": [r for r in up[:MOST] if r["day"] > 0], "down": [r for r in down[:MOST] if r["day"] < 0]}


def _from_file(day: str, rows: dict) -> dict:
    """The day's lists from NSE's official end-of-day file."""
    found = db.cache_get(f"movers:{day}", 30 * 86400)
    if found is None:
        book, listed, least = [], {**universe.listed_equities()}, config.get("penny_price")
        for key, r in rows.items():
            symbol, series = key.split("|")
            if series in ("EQ", "BE") and symbol in listed and r["turnover"] >= FLOOR and r["close"] >= least and r["prev"] > 0:
                book.append({"symbol": symbol, "name": listed[symbol]["name"], "price": r["close"], "day": round(100 * (r["close"] / r["prev"] - 1), 2), "turnover": r["turnover"], "locked": ""})
        for r in [x for x in book if abs(x["day"]) > 20.5]:
            true = _true_move(r["symbol"], day, r["day"])
            if true is None:
                book.remove(r)
            else:
                r["day"] = round(true, 2)
        found = _rank(book)
        db.cache_put(f"movers:{day}", found)
    return {"day": day, "live": False, **found}


def _pool() -> list[dict]:
    """Every ordinary share that trades enough to matter, busiest first."""
    least, out = config.get("penny_price"), {}
    for segment in universe.SIZE:
        for r in universe.members(segment):
            if r["turnover"] >= FLOOR and r["close"] >= least:
                out[r["symbol"]] = r
    return sorted(out.values(), key=lambda r: -r["turnover"])


def _live(full: bool) -> dict | None:
    """Today's lists from live prices, or None before the first trade of the day."""
    global _short, _swept
    feed, pool = feeds.active(), _pool()
    if not feed.realtime:
        pool = pool[:300]  # free prices arrive one share at a time
    items = pool if full or not _short or not feed.realtime else _short
    found = feeds.quotes([indices.NIFTY, indices.SENSEX, *items], max(0.5, 0.8 * config.get("movers_every")) if feed.realtime else 240)
    today, rows = clock.now().date(), []
    for i in items:
        q = found.get(i["symbol"])
        if q and q.prev_close > 0 and datetime.fromtimestamp(q.ts, clock.IST).date() == today:
            locked = "No sellers: at its upper limit" if q.upper and q.price >= q.upper - 1e-6 else "No buyers: at its lower limit" if q.lower and q.price <= q.lower + 1e-6 else ""
            rows.append({"symbol": i["symbol"], "name": i["name"], "price": q.price, "day": round(100 * (q.price / q.prev_close - 1), 2), "turnover": q.price * q.volume, "locked": locked})
    if not rows:
        return None
    if items is not _short:
        big = {r["symbol"] for r in sorted(rows, key=lambda r: -abs(r["day"]))[:SHORTLIST]}
        _short, _swept = [i for i in items if i["symbol"] in big], time.time()
    return {"day": today.isoformat(), "live": True, **_rank(rows)}


def refresh() -> dict:
    """Bring both days up to date once."""
    with _lock:
        latest = universe.latest_bhav()
        now, error, note, today = clock.now(), "", "", None
        running = now.weekday() < 5 and now.time() >= clock.OPEN and latest["day"] < now.date().isoformat()
        if running:
            today = _live(time.time() - _swept >= SWEEP or config.get("movers_every") >= SWEEP)
            if today is None:
                error = feeds.last_error
        if today:
            before = _from_file(latest["day"], latest["rows"])
            if not feeds.active().realtime:
                note = "These prices run 15 minutes late and cover the 300 busiest shares. Connect Upstox in Settings for live ones"
        else:
            today = _from_file(latest["day"], latest["rows"])
            before = _earlier(latest["day"])
        board.update(at=time.time(), live=today["live"], today=today, before=before, note=note, error=error)
        return board


def _earlier(day: str) -> dict | None:
    """The session before `day`."""
    at = date.fromisoformat(day)
    for _ in range(9):
        at = clock.previous_weekday(at)
        found = db.cache_get(f"movers:{at.isoformat()}", 30 * 86400)
        if found:
            return {"day": at.isoformat(), "live": False, **found}
        rows = universe.day_file(at)
        if rows:
            return _from_file(at.isoformat(), rows)
    return None


def view() -> dict:
    global _asked
    _asked = time.time()
    if not board["at"]:
        refresh()
    return {**board, "every": pause(), "chosen": config.get("movers_every"), "show": config.get("movers_show")}


def pause() -> float:
    """Seconds between refreshes right now. Slower than you chose only when nobody is
    looking, prices are the delayed ones, or the price source's limit is near."""
    every = float(config.get("movers_every"))
    feed = feeds.active()
    if not feed.realtime:
        return max(every, 300.0)
    if time.time() - _asked > WATCHED:
        every = max(every, SWEEP)
    if feed.name == "upstox" and feed.room() < 300:
        every = max(every, 15.0)
    return every


def loop(stop: threading.Event) -> None:
    while not stop.wait(0.25):
        try:
            open_now = clock.is_session_time()
            due = pause() if open_now else 1800.0
            if board["at"] and time.time() - board["at"] < due:
                continue
            if board["at"] or open_now or time.time() - _asked < WATCHED:
                refresh()
        except Exception as exc:
            log.warning("Top performers: %s", type(exc).__name__)
            board.update(error="Prices did not arrive. Trying again", at=board["at"] or 0.0)
            if stop.wait(10):
                return

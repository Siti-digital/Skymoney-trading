"""Candles shorter than a day, as the same date x symbol tables that daily prices use.

Yahoo gives 60 days of 15-minute candles and two to three years of hourly ones, 15 minutes
late. What was downloaded is kept, so the history to learn from grows with use. During
market hours today's candles come from Upstox when it is connected, because they are live.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from datetime import time as clock_time
from urllib.parse import quote as urlquote

import numpy as np
import pandas as pd

from .. import clock, db
from ..net import NetError
from . import feeds, prices

log = logging.getLogger("skymoney")
LATE = 15  # minutes by which Yahoo trails the market
KEEP = {15: 7000, 60: 5200}  # candles kept for each share: about a year, and three
READ = 3500  # the newest candles a scan looks at, so that a whole section fits in memory
BASE = {15: 15, 30: 15, 60: 60, 180: 60}  # which saved candle each size is built from
OPENS = 9 * 60 + 15
MOST_LIVE = 200  # shares whose running day is asked from Upstox, one request each


def _settled(now: datetime | None = None) -> float:
    """Candles saved after this moment are as new as Yahoo's can be."""
    now = now or clock.now()
    done = clock_time(15, 30 + LATE + 5)
    if now.weekday() < 5 and clock.OPEN <= now.time() < done:
        return (now - timedelta(minutes=LATE)).timestamp()
    day = now.date() if now.weekday() < 5 and now.time() >= done else clock.previous_weekday(now.date())
    return datetime.combine(day, done, clock.IST).timestamp()


def _finished(f: pd.DataFrame, minutes: int, late: int) -> pd.DataFrame:
    """Only candles that are over. The last one of a day ends with the market."""
    now = pd.Timestamp(clock.now().replace(tzinfo=None))
    ends = np.minimum(f.index + pd.Timedelta(minutes=minutes), f.index.normalize() + pd.Timedelta(hours=15, minutes=30))
    return f[ends + pd.Timedelta(minutes=late) <= now]


def _in_hours(f: pd.DataFrame) -> pd.DataFrame:
    at = f.index.hour * 60 + f.index.minute
    return f[(at >= OPENS) & (at < 15 * 60 + 30)]


def _download(symbols: list[str], minutes: int) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    raw = yf.download([prices.ticker(s) for s in symbols], period="60d" if minutes < 60 else "730d", interval=f"{minutes}m", auto_adjust=False,
                      actions=False, group_by="ticker", progress=False, threads=8, timeout=30)
    out = {}
    if raw is None or raw.empty:
        return out
    raw.index = raw.index.tz_convert(clock.IST).tz_localize(None)
    for s in symbols:
        if prices.ticker(s) in raw.columns.get_level_values(0):
            f = _in_hours(_finished(prices._clean(raw[prices.ticker(s)].rename(columns=str.lower)), minutes, LATE))
            if len(f):
                out[s] = f
    return out


def _join(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """Adds saved candles from before `new`. After a split Yahoo rewrites its history, and
    then the saved ones no longer fit and are dropped."""
    if old is None or not len(old):
        return new
    same = old.index.intersection(new.index)
    if not len(same) or abs(float((old["close"][same] / new["close"][same]).median()) - 1) > 0.02:
        return new
    return pd.concat([old[old.index < new.index[0]], new])


def _saved(symbol: str, minutes: int, newer_than: float) -> pd.DataFrame | None:
    hit = db.hist_get(f"{symbol}|{minutes}m", newer_than)
    if hit is None:
        return None
    return pd.DataFrame(hit[1].reshape(-1, len(prices.FIELDS)), index=pd.to_datetime(hit[0].astype("int64"), unit="m"), columns=list(prices.FIELDS))


def _save(symbol: str, minutes: int, f: pd.DataFrame | None) -> None:
    if f is None:
        return db.hist_put(f"{symbol}|{minutes}m", np.zeros(0), np.zeros((0, len(prices.FIELDS))))
    at = (f.index - pd.Timestamp(0)) // pd.Timedelta(minutes=1)
    db.hist_put(f"{symbol}|{minutes}m", np.asarray(at), f.to_numpy())


def _evening() -> float:
    """Candles saved after this moment hold every day before today."""
    return datetime.combine(clock.previous_weekday(clock.now().date()), clock_time(15, 30 + LATE + 5), clock.IST).timestamp()


def load(symbols: list[str], minutes: int, progress=None, past: bool = False) -> dict[str, pd.DataFrame]:
    """Finished candles of 15 or 60 minutes, stamped with their start in Indian time. With
    `past` a copy that ends yesterday will do, because today's come from elsewhere."""
    fresh, out, missing = _evening() if past else _settled(), {}, []
    for s in symbols:
        f = _saved(s, minutes, fresh)
        if f is None:
            missing.append(s)
        elif len(f):
            out[s] = f
    for i in range(0, len(missing), 40):
        part = missing[i:i + 40]
        try:
            got = _download(part, minutes)
        except Exception as exc:  # an old copy is better than no answer
            log.warning("Short candles: %s", type(exc).__name__)
            got = {}
        for s in part:
            old = _saved(s, minutes, 0)
            if s in got:
                out[s] = _join(old, got[s]).iloc[-KEEP[minutes]:]
                _save(s, minutes, out[s])
            elif old is not None and len(old):
                out[s] = old
            elif got:  # Yahoo knows the others but not this one
                _save(s, minutes, None)
        if progress:
            progress(min(i + 40, len(missing)), len(missing))
    return out


def _live(items: list[dict], minutes: int) -> dict[str, pd.DataFrame]:
    """Today's finished candles from Upstox, while the market is open."""
    feed = feeds.FEEDS["upstox"]
    if not clock.is_session_time() or feed.ready() or len(items) > MOST_LIVE or feed.room() < 2 * len(items) + 200:
        return {}

    def one(item: dict):
        try:
            key = feed.key(item)
            rows = (feed._get(f"/v3/historical-candle/intraday/{urlquote(key, safe='')}/minutes/{minutes}") or {}).get("candles") if key else None
            if not rows:
                return None
            f = pd.DataFrame([[float(x) for x in r[1:6]] for r in rows], columns=list(prices.FIELDS),
                             index=pd.DatetimeIndex([datetime.fromisoformat(r[0]).astimezone(clock.IST).replace(tzinfo=None) for r in rows]))
            return _in_hours(_finished(prices._clean(f), minutes, 0))
        except (NetError, ValueError, TypeError, IndexError, KeyError) as exc:
            log.warning("Live candles: %s", type(exc).__name__)
            return None
    with ThreadPoolExecutor(6) as pool:
        return {i["symbol"]: f for i, f in zip(items, pool.map(one, items)) if f is not None and len(f)}


def group(f: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Larger candles from smaller ones, counted from the opening bell. "180" is half a
    session: up to 12:15, and the rest."""
    at = f.index.hour * 60 + f.index.minute - OPENS
    slot = np.minimum(at // 180, 1) * 180 if minutes == 180 else at // minutes * minutes
    start = f.index.normalize() + pd.to_timedelta(slot + OPENS, unit="m")
    return f.groupby(start).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})


def _end(start: pd.Timestamp, minutes: int) -> pd.Timestamp:
    """When a candle is over. The last of a day ends with the market, and the second half-day one runs until then."""
    close = start.normalize() + pd.Timedelta(hours=15, minutes=30)
    return close if minutes == 180 and start.hour >= 12 else min(start + pd.Timedelta(minutes=minutes), close)


def until(p: prices.Panel, minutes: int) -> str:
    return _end(p.close.index[-1], minutes).isoformat()


def _whole(f: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Leaves out a last large candle whose small ones are not all in yet."""
    return f if not len(f) or _end(f.index[-1], minutes) <= pd.Timestamp(clock.now().replace(tzinfo=None)) else f.iloc[:-1]


def panel(items: list[dict], minutes: int, per_day: int, progress=None, past: bool = False) -> prices.Panel:
    """Candles for these shares lined up with NIFTY's. Shares without any keep an empty
    column, so that they get no vote instead of a wrong one. The live bot asks with `past`,
    so that it does not download weeks of candles again every 15 minutes."""
    from . import indices
    base, symbols = BASE[minutes], [i["symbol"] for i in items]
    frames = load([prices.INDEX, *symbols], base, progress, past)
    for s, today in _live([indices.NIFTY, *items], base).items():
        if s in frames:
            frames[s] = pd.concat([frames[s][frames[s].index < today.index[0].normalize()], today])
    if prices.INDEX not in frames or len(frames) < 2:
        raise RuntimeError("No short candles arrived. Check your internet connection and try again")
    frames = {s: prices._join_events(f) for s, f in frames.items()}
    if minutes != base:
        frames = {s: _whole(group(f, minutes), minutes) for s, f in frames.items()}
    index = frames.pop(prices.INDEX)["close"].iloc[-READ:]
    p = prices.panel(frames, index, gap=per_day)
    for k in (*prices.FIELDS, "dividend"):
        setattr(p, k, getattr(p, k).reindex(columns=symbols))
    p.busy, p.swing = _usual(p.volume), _usual(np.log(p.close).diff().abs())
    return p


def _usual(x: pd.DataFrame) -> pd.Series:
    """How large `x` usually is at each time of day, against the average candle: the group's
    own habit over the 20 sessions before. Mornings are always busy, and that is no signal."""
    day, at = x.index.normalize(), x.index.hour * 60 + x.index.minute
    share = (x / x.groupby(day).transform("mean").replace(0, np.nan)).mean(axis=1)
    table = share.groupby([day, at]).mean().unstack()
    habit = table.rolling(20, min_periods=5).mean().shift().stack()
    return pd.Series(habit.reindex(pd.MultiIndex.from_arrays([day, at])).to_numpy(), x.index).fillna(1.0).clip(lower=0.1)


def age(p: prices.Panel) -> float:
    """Days since the newest candle."""
    return (time.time() - p.close.index[-1].tz_localize(clock.IST).timestamp()) / 86400

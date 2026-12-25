"""Candles for the price chart, from one day of minutes to ten years of months.

Upstox gives live candles when its token is saved, whichever feed is chosen for
prices. Otherwise the free public ones are used, which run 15 minutes late.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote as urlquote

import pandas as pd

from .. import clock
from ..net import NetError
from . import feeds, funds, prices

log = logging.getLogger("skymoney")
DAY = 86400
# range: calendar days shown, size of one candle in minutes (0 for daily and longer), days in one candle
SPANS = {"1D": (1, 5, 0), "5D": (5, 15, 0), "1W": (7, 30, 0), "1M": (31, 60, 0), "5M": (153, 0, 1), "10M": (305, 0, 1), "1Y": (365, 0, 1), "5Y": (1826, 0, 7), "10Y": (3652, 0, 30)}
_memo: dict[tuple, tuple[float, dict]] = {}


def _upstox(item: dict, minutes: int, days: int) -> list[list]:
    feed = feeds.FEEDS["upstox"]
    key = feed.key(item)
    if feed.ready() or not key:
        return []
    name, today = f"{urlquote(key, safe='')}/minutes/{minutes}", clock.now().date()
    found = (feed._get(f"/v3/historical-candle/intraday/{name}") or {}).get("candles") or []
    # A few spare days cover weekends and holidays. The last sessions are picked below.
    # Upstox allows one month a request for short candles and three months for hourly ones.
    since = today - timedelta(days=min(days + 6, 30 if minutes <= 15 else 85))
    found = found + ((feed._get(f"/v3/historical-candle/{name}/{today - timedelta(days=1)}/{since}") or {}).get("candles") or [])
    rows = {int(datetime.fromisoformat(c[0]).timestamp()): [float(x) for x in c[1:6]] for c in found}
    return [[t, *rows[t]] for t in sorted(rows)]


def _public(item: dict, minutes: int, days: int) -> list[list]:
    import yfinance as yf
    f = yf.download(prices.ticker(item["symbol"]), period=f"{min(days + 6, 59)}d" if days > 1 else "5d", interval=f"{minutes}m", auto_adjust=False, progress=False,
                    threads=False, timeout=15, multi_level_index=False)
    if f is None or f.empty:
        return []
    f = f.dropna(subset=["Close"])
    return [[int(t.timestamp()), *(float(x) for x in v)] for t, v in zip(f.index, f[["Open", "High", "Low", "Close", "Volume"]].to_numpy())]


def _sessions(rows: list[list], span: str, days: int) -> list[list]:
    """Only the sessions the range asks for, counted in trading days where people expect that."""
    day = lambda r: datetime.fromtimestamp(r[0], clock.IST).date()  # noqa: E731
    seen = sorted({day(r) for r in rows})
    if not seen:
        return []
    first = seen[-min(days, len(seen))] if span in ("1D", "5D") else seen[-1] - timedelta(days=days)
    return [r for r in rows if day(r) >= first]


def _stamp(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=clock.IST).timestamp())


def _daily(item: dict, days: int, group: int) -> list[list]:
    if item["kind"] == "mf":
        navs = funds.histories([item["symbol"][2:]])[item["symbol"][2:]]
        f = pd.DataFrame({"close": [v for _, v in navs]}, index=pd.DatetimeIndex([date.fromordinal(d) for d, _ in navs]))
        f = f.assign(open=f["close"].shift().fillna(f["close"]), volume=0.0)
        f = f.assign(high=f[["open", "close"]].max(axis=1), low=f[["open", "close"]].min(axis=1))[["open", "high", "low", "close", "volume"]].sort_index()
    elif item["kind"] == "bond":
        p = prices.bond_panel([item["symbol"]])
        if item["symbol"] not in p.close:
            return []
        f = p.frame(item["symbol"])
    elif days > 1826:
        f = prices.load_since_2007([item["symbol"]], clock.now().date()).get(item["symbol"])
    else:
        f = prices.load([item["symbol"]]).get(item["symbol"])
    if f is None or not len(f):
        return []
    f = f[f.index >= pd.Timestamp(clock.now().date() - timedelta(days=days))]
    if group > 1:  # weeks start on Monday, months on the 1st
        label = f.index.to_period("W" if group == 7 else "M").start_time
        f = f.groupby(label).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return [[_stamp(d.date()), *(float(x) for x in v[:5])] for d, v in zip(f.index, f.to_numpy())]


def _today(rows: list[list], item: dict, q, group: int) -> None:
    """Adds the running day, or the running week or month, to daily candles."""
    if not q or not rows:
        return
    d = datetime.fromtimestamp(q.ts, clock.IST).date()
    start = _stamp(d if group == 1 else d - timedelta(days=d.weekday()) if group == 7 else d.replace(day=1))
    if start > rows[-1][0] and 0.4 < q.price / rows[-1][4] < 2.5:
        rows.append([start, q.price, q.price, q.price, q.price, q.volume])
    elif start == rows[-1][0] and group == 1 and q.price:
        rows[-1][2:5] = [max(rows[-1][2], q.price), min(rows[-1][3], q.price), q.price]


def candles(item: dict, span: str) -> dict:
    """{rows: [[start time, open, high, low, close, volume], ...], step, live, source}"""
    if span not in SPANS:
        raise ValueError("Unknown chart range")
    days, minutes, group = SPANS[span]
    if minutes and item["kind"] == "mf":
        raise ValueError("A mutual fund has one price a day. Choose 5M or longer")
    session = clock.is_session_time()
    key, keep = (item["symbol"], span), (15 if session else 600) if minutes else 900
    hit = _memo.get(key)
    if hit and time.time() - hit[0] < keep:
        return hit[1]
    rows, live, source = [], False, "" if minutes else "Fund house prices from AMFI" if item["kind"] == "mf" else "NSE daily prices"
    if minutes:
        if item["kind"] != "mf":
            try:
                rows = _sessions(_upstox(item, minutes, days), span, days)
                live, source = bool(rows), "Upstox"
            except (NetError, ValueError, TypeError, IndexError) as exc:
                log.warning("Upstox candles failed: %s", type(exc).__name__)
        if not rows and item["kind"] != "bond":
            rows, source = _sessions(_public(item, minutes, days), span, days), "Yahoo, 15 minutes late"
    else:
        rows = _daily(item, days, group)
        if item["kind"] in ("equity", "etf", "index"):
            _today(rows, item, feeds.quotes([item]).get(item["symbol"]), group)
    out = {"rows": [[t, *(round(x, 2) for x in v[:4]), int(v[4])] for t, *v in rows], "step": minutes * 60 or group * DAY, "minutes": minutes, "live": live, "source": source}
    if len(_memo) > 200:
        _memo.clear()
    if rows:
        _memo[key] = (time.time(), out)
    return out

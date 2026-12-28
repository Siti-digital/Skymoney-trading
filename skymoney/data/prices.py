"""Daily price history as aligned date x symbol tables."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .. import clock, db

logging.getLogger("yfinance").setLevel(logging.CRITICAL)
INDEX = "^NSEI"
FIELDS = ("open", "high", "low", "close", "volume")


@dataclass
class Panel:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    index: pd.Series  # NIFTY 50 close on the same dates
    member: pd.DataFrame | None = None  # True while a stock belonged to the group; None means always
    dividend: pd.DataFrame | None = None  # rupees a share, on the day the stock went ex-dividend
    busy: pd.Series | None = None  # candles shorter than a day: the usual volume at that time of day, 1 on average
    swing: pd.Series | None = None  # and the usual size of a move

    @property
    def symbols(self) -> list[str]:
        return list(self.close.columns)

    def frame(self, symbol: str) -> pd.DataFrame:
        return pd.DataFrame({f: getattr(self, f)[symbol] for f in FIELDS}).dropna(subset=["close"])


def ticker(symbol: str) -> str:
    return symbol if symbol.startswith("^") or "." in symbol else f"{symbol}.NS"


def _clean(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop rows that cannot be real trades and repair impossible high/low values."""
    f = frame[[*FIELDS, *(["adj"] if "adj" in frame else [])]].astype(float)
    f = f[(f[["open", "high", "low", "close"]] > 0).all(axis=1)]
    f["volume"] = f["volume"].fillna(0).clip(lower=0)
    f["high"] = f[["open", "high", "close"]].max(axis=1)
    f["low"] = f[["open", "low", "close"]].min(axis=1)
    return f[~f.index.duplicated(keep="last")].sort_index()


def _download(symbols: list[str], years: int, start: str = "") -> dict[str, pd.DataFrame]:
    import yfinance as yf
    raw = yf.download([ticker(s) for s in symbols], **({"start": start} if start else {"period": f"{years}y"}), interval="1d", auto_adjust=False,
                      actions=False, group_by="ticker", progress=False, threads=8, timeout=30 if start else 20)
    out = {}
    if raw is None or raw.empty:
        return out
    cutoff = clock.last_close_time().date()
    for s in symbols:
        if ticker(s) not in raw.columns.get_level_values(0):
            continue
        f = raw[ticker(s)].rename(columns=str.lower).rename(columns={"adj close": "adj"})
        f = _clean(f)
        f = f[f.index.date <= cutoff]  # never treat a half-finished day as a full bar
        if len(f):
            out[s] = f
    return out


def _to_frame(days: np.ndarray, values: np.ndarray) -> pd.DataFrame:
    index = pd.DatetimeIndex([date.fromordinal(int(d)) for d in days])
    return pd.DataFrame(values, index=index, columns=[*FIELDS, "adj"][:values.shape[1]])


def _add_bar(f: pd.DataFrame, day, bar: list[float]) -> None:
    """Append one day. A new bar has no later dividends, so its adjusted close is its close."""
    f.loc[day] = [*bar, bar[3]] if "adj" in f else bar


def _dividends(f: pd.DataFrame) -> pd.Series:
    """Yahoo's adjusted close steps down by dividend / previous close on each ex-date."""
    if "adj" not in f:
        return pd.Series(0.0, index=f.index)
    k = f["adj"] / f["close"]
    share = 1 - k.shift() / k
    return (share * f["close"].shift()).where((share > 0.0002) & (share < 0.5), 0.0)


def load(symbols: list[str], years: int = 5, progress=None, age: float = 0.0) -> dict[str, pd.DataFrame]:
    """`age` accepts a saved history up to that many seconds old. By default it must
    hold the latest finished session."""
    fresh_after = min(clock.last_close_time().timestamp(), time.time() - age)
    out, missing = {}, []
    for s in symbols:
        hit = db.hist_get(s, fresh_after)
        if hit is None or (len(hit[0]) and hit[1].shape[1] < 6):  # saved before dividends were kept
            missing.append(s)
        elif len(hit[0]):
            out[s] = _to_frame(*hit)
    batch = 40
    for i in range(0, len(missing), batch):
        part = missing[i:i + batch]
        got = _download(part, years)
        for s in part:
            f = got.get(s)
            if f is not None:
                db.hist_put(s, np.array([d.toordinal() for d in f.index.date]), f.to_numpy())
                out[s] = f
            else:
                old = db.hist_get(s, 0)
                if old is not None and len(old[0]):
                    out[s] = _to_frame(*old)
                elif age and got:  # Yahoo answered for others and does not know this one: ask again when `age` is over
                    db.hist_put(s, np.empty(0), np.empty((0, 6)))
        if progress:
            progress(min(i + batch, len(missing)), len(missing))
    return out


def load_since_2007(symbols: list[str], end: date, progress=None) -> dict[str, pd.DataFrame]:
    """Full histories for tests of older years, kept apart from the everyday ones.
    A saved copy is good for as long as it reaches past `end`."""
    fresh = min(clock.last_close_time(), datetime(end.year, end.month, end.day, tzinfo=clock.IST) + timedelta(days=7)).timestamp()
    out, missing = {}, []
    for s in symbols:
        hit = db.hist_get(f"{s}|2007", fresh)
        if hit is None:
            missing.append(s)
        elif len(hit[0]):
            out[s] = _to_frame(*hit)
    for i in range(0, len(missing), 40):
        part = missing[i:i + 40]
        got = _download(part, 0, "2006-12-01")
        for s in part:
            f = got.get(s)
            if f is not None:
                db.hist_put(f"{s}|2007", np.array([d.toordinal() for d in f.index.date]), f.to_numpy())
                out[s] = f
        if got:  # remember names Yahoo does not know, but not when the download itself failed
            for s in set(part) - set(got):
                db.hist_put(f"{s}|2007", np.zeros(0), np.zeros((0, 6)))
        if progress:
            progress(min(i + 40, len(missing)), len(missing))
    return out


def panel(frames: dict[str, pd.DataFrame], index: pd.Series, gap: int = 5) -> Panel:
    """Align on the index calendar. Gaps of up to `gap` rows carry the last close
    forward with zero volume, longer gaps stay empty."""
    days = index.index
    close = pd.DataFrame({s: f["close"] for s, f in frames.items()}).reindex(days)
    filled = close.ffill(limit=gap)
    parts = {}
    for field in ("open", "high", "low"):
        raw = pd.DataFrame({s: f[field] for s, f in frames.items()}).reindex(days)
        parts[field] = raw.where(raw.notna(), filled)
    volume = pd.DataFrame({s: f["volume"] for s, f in frames.items()}).reindex(days).where(filled.notna())
    return Panel(close=filled, volume=volume.fillna(0).where(filled.notna()), index=index, **parts,
                 dividend=pd.DataFrame({s: _dividends(f) for s, f in frames.items()}).reindex(days).fillna(0.0))


def _join_events(f: pd.DataFrame) -> pd.DataFrame:
    """Yahoo leaves demergers in as crashes, and dates a few splits wrongly or for
    some days only. Trading limits make a real overnight move of that size very rare,
    so scale the prices before one to match. Both ways: joining only the falls would
    turn a single bad day into a profit. A gap after a long suspension can be real and
    is left alone, and so is a small step in a share worth a rupee or two."""
    last = f["close"].shift()
    gap, away = f["open"] / last, f.index.to_series().diff().dt.days
    fell, rose = (gap < 0.72) & (last >= 2), (gap > 1.39) & ((last >= 2) | (gap > 4))
    wrong = (gap < 0.25) & (f["open"] > 0)  # a tenth of the price, even below two rupees, is a unit split
    found = (fell | rose | wrong) & (away <= 7)
    if not found.any():
        return f
    # Everything before each event shrinks by it, and by every later one.
    factor = gap.where(found, 1.0)[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    f = f.copy()
    for k in f.columns.difference(["volume"]):
        f[k] *= factor
    f["volume"] /= factor
    return f


def _fill_index(frames: dict[str, pd.DataFrame]) -> None:
    """Every table is lined up on NIFTY's dates, so a day missing from Yahoo's
    NIFTY history would vanish for every stock. Fill such days from NSE."""
    from . import indices
    if INDEX not in frames or len(frames) < 2:
        return
    index, counts = frames[INDEX], {}
    for s, f in frames.items():
        if s != INDEX:
            for d in f.index.difference(index.index):
                counts[d] = counts.get(d, 0) + 1
    seen = [d for d, n in counts.items() if n * 2 >= len(frames) - 1 and index.index[0] < d < index.index[-1]]
    for d in sorted(seen)[-20:]:
        bar = indices.nifty_bar(d.date())
        if bar:
            _add_bar(index, d, bar)
    frames[INDEX] = index.sort_index()


def _append_nse_day(frames: dict[str, pd.DataFrame]) -> None:
    """Yahoo publishes the latest daily bar hours late. NSE's own file is out the
    same evening, so add that day where it lines up with the history."""
    from . import feeds, indices, universe
    try:
        bhav = universe.latest_bhav()
    except Exception:
        return
    day = pd.Timestamp(bhav["day"])
    if INDEX in frames and frames[INDEX].index[-1] < day:
        bar = indices.nifty_bar(day.date())
        if not bar:
            q = feeds.PublicFeed().quotes([{"symbol": INDEX}]).get(INDEX)
            if not q or pd.Timestamp.fromtimestamp(q.ts, clock.IST).date() != day.date():
                return
            bar = [q.prev_close, max(q.price, q.prev_close), min(q.price, q.prev_close), q.price, 0.0]
        _add_bar(frames[INDEX], day, bar)
    for s, f in frames.items():
        row = bhav["rows"].get(f"{s}|EQ") or bhav["rows"].get(f"{s}|BE")
        # A mismatch with yesterday's close means a split or bonus that Yahoo has
        # not applied yet: leave the bar out rather than invent a crash.
        if row and f.index[-1] < day and row["prev"] > 0 and abs(f["close"].iloc[-1] / row["prev"] - 1) < 0.02:
            _add_bar(f, day, [row[k] for k in FIELDS])


def load_panel(symbols: list[str], years: int = 5, progress=None, extra: dict[str, pd.DataFrame] | None = None) -> Panel:
    """`extra` holds ready-made histories, such as companies no longer listed."""
    frames = {s: _join_events(f) for s, f in load([INDEX, *symbols], years, progress).items()} | (extra or {})
    _append_nse_day(frames)
    _fill_index(frames)
    if INDEX not in frames:
        raise RuntimeError("Could not load NIFTY 50 history. Check your internet connection.")
    index = frames.pop(INDEX)["close"]
    if not frames:
        raise RuntimeError("No price history came back for this section.")
    return panel(frames, index)


def bond_panel(symbols: list[str], sessions: int = 90) -> Panel:
    from . import universe
    history = universe.bond_history(sessions)
    frames = load([INDEX])
    for s in symbols:
        rows = history.get(s)
        if rows:
            a = np.array(rows, dtype=float)
            frames[s] = _clean(_to_frame(a[:, 0], a[:, 1:]))
    if len(frames) < 2:
        raise RuntimeError("No bond trades found.")
    _fill_index(frames)
    return panel(frames, frames.pop(INDEX)["close"].iloc[-sessions:])

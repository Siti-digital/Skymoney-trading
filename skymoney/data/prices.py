"""Daily price history as aligned date x symbol tables."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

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

    @property
    def symbols(self) -> list[str]:
        return list(self.close.columns)

    def frame(self, symbol: str) -> pd.DataFrame:
        return pd.DataFrame({f: getattr(self, f)[symbol] for f in FIELDS}).dropna(subset=["close"])


def ticker(symbol: str) -> str:
    return symbol if symbol.startswith("^") or "." in symbol else f"{symbol}.NS"


def _clean(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop rows that cannot be real trades and repair impossible high/low values."""
    f = frame[list(FIELDS)].astype(float)
    f = f[(f[["open", "high", "low", "close"]] > 0).all(axis=1)]
    f["volume"] = f["volume"].fillna(0).clip(lower=0)
    f["high"] = f[["open", "high", "close"]].max(axis=1)
    f["low"] = f[["open", "low", "close"]].min(axis=1)
    return f[~f.index.duplicated(keep="last")].sort_index()


def _download(symbols: list[str], years: int) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    raw = yf.download([ticker(s) for s in symbols], period=f"{years}y", interval="1d", auto_adjust=False, actions=False,
                      group_by="ticker", progress=False, threads=8, timeout=20)
    out = {}
    if raw is None or raw.empty:
        return out
    cutoff = clock.last_close_time().date()
    for s in symbols:
        if ticker(s) not in raw.columns.get_level_values(0):
            continue
        f = raw[ticker(s)].rename(columns=str.lower)
        f = _clean(f)
        f = f[f.index.date <= cutoff]  # never treat a half-finished day as a full bar
        if len(f):
            out[s] = f
    return out


def _to_frame(days: np.ndarray, values: np.ndarray) -> pd.DataFrame:
    index = pd.DatetimeIndex([date.fromordinal(int(d)) for d in days])
    return pd.DataFrame(values, index=index, columns=list(FIELDS))


def load(symbols: list[str], years: int = 5, progress=None) -> dict[str, pd.DataFrame]:
    fresh_after = clock.last_close_time().timestamp()
    out, missing = {}, []
    for s in symbols:
        hit = db.hist_get(s, fresh_after)
        if hit is None:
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
        if progress:
            progress(min(i + batch, len(missing)), len(missing))
    return out


def panel(frames: dict[str, pd.DataFrame], index: pd.Series) -> Panel:
    """Align on the index calendar. Gaps of up to 5 sessions carry the last close
    forward with zero volume, longer gaps stay empty."""
    days = index.index
    close = pd.DataFrame({s: f["close"] for s, f in frames.items()}).reindex(days)
    filled = close.ffill(limit=5)
    parts = {}
    for field in ("open", "high", "low"):
        raw = pd.DataFrame({s: f[field] for s, f in frames.items()}).reindex(days)
        parts[field] = raw.where(raw.notna(), filled)
    volume = pd.DataFrame({s: f["volume"] for s, f in frames.items()}).reindex(days).where(filled.notna())
    return Panel(close=filled, volume=volume.fillna(0).where(filled.notna()), index=index, **parts)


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
            index.loc[d] = bar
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
        frames[INDEX].loc[day] = bar
    for s, f in frames.items():
        row = bhav["rows"].get(f"{s}|EQ") or bhav["rows"].get(f"{s}|BE")
        # A mismatch with yesterday's close means a split or bonus that Yahoo has
        # not applied yet: leave the bar out rather than invent a crash.
        if row and f.index[-1] < day and row["prev"] > 0 and abs(f["close"].iloc[-1] / row["prev"] - 1) < 0.02:
            f.loc[day] = [row[k] for k in FIELDS]


def load_panel(symbols: list[str], years: int = 5, progress=None) -> Panel:
    frames = load([INDEX, *symbols], years, progress)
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

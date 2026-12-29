"""Which companies made up each size group in the past, so that a backtest can
include the ones that later shrank, merged or failed.

The lists are AMFI's official half-yearly rankings of listed companies by average
market value. They begin in 2018. For 2008 to 2017, companies are ranked by the
value traded each day over the previous six months instead. They ship with the app as past.bin.xz, together with prices of
companies that have since left NSE. tools/build_history.py rebuilds the file.
"""

from __future__ import annotations

import json
import lzma
from bisect import bisect_right
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

from ..paths import resource
from .universe import SIZE


@lru_cache(1)
def _file() -> dict:
    return unpack(resource("data", "past.bin.xz").read_bytes())


def pack(body: dict) -> bytes:
    """One small file: a line of JSON, then every price bar column by column. Prices
    are kept to about six digits, which text would need ten times the memory for."""
    groups = [("prices", s, r) for s, r in body["prices"].items()] + [("repairs", s, r) for s, r in body["repairs"].items()]
    a = np.concatenate([np.array(r, dtype=float) for _, _, r in groups])
    head = {k: v for k, v in body.items() if k not in ("prices", "repairs")} | {"index": [[g, s, len(r)] for g, s, r in groups]}
    close = np.round(np.log(np.maximum(a[:, 4], 1e-4)) * 1e5).astype("<i4")
    rest = [np.round(np.log(np.maximum(a[:, k], 1e-4)) * 1e5).astype("<i4") - close for k in (1, 2, 3)]
    volume = np.round(np.log1p(a[:, 5]) * 1e3).astype("<i4")
    cols = np.stack([np.diff(a[:, 0], prepend=0), np.diff(close, prepend=0), *rest, volume]).astype("<i4")
    bytes_ = cols.view(np.uint8).reshape(6, -1, 4).transpose(0, 2, 1).tobytes()  # similar bytes side by side compress better
    return lzma.compress(json.dumps(head, separators=(",", ":")).encode() + b"\n" + bytes_, preset=6)


def unpack(raw: bytes) -> dict:
    head, _, blob = lzma.decompress(raw).partition(b"\n")
    body = json.loads(head)
    cols = np.frombuffer(blob, np.uint8).reshape(6, 4, -1).transpose(0, 2, 1).copy().view("<i4")[:, :, 0]
    close = np.cumsum(cols[1], dtype="i4")
    a = np.empty((cols.shape[1], 6))
    a[:, 0], a[:, 4], a[:, 5] = np.cumsum(cols[0], dtype="i4"), np.exp(close / 1e5), np.round(np.expm1(cols[5] / 1e3))
    for n, k in enumerate((1, 2, 3)):
        a[:, k] = np.exp((cols[2 + n] + close) / 1e5)
    body.update(prices={}, repairs={})
    at = 0
    for group, s, n in body.pop("index"):
        body[group][s] = a[at:at + n]
        at += n
    return body


def longest(segment: str) -> int:
    """How many companies of a section the lists of the past hold."""
    first, last = SIZE[segment]
    return max(len(p["symbols"][first:last]) for p in _file()["lists"])


def groups(segment: str, count: int, sectors: dict[str, str] | None = None, sector: str = "") -> list[tuple[date, list[str]]]:
    """(first day, companies) for each half-year, largest first, as ranked at the time."""
    first, last = SIZE[segment]
    out = []
    for part in _file()["lists"]:
        found = part["symbols"][first:last]
        if sector:
            found = [s for s in found if (sectors or {}).get(s) == sector]
        out.append((date.fromisoformat(part["from"]), found[:count]))
    return out


def current(parts: list[tuple[date, list[str]]], since: date) -> list[tuple[date, list[str]]]:
    """Only the half-years that matter from `since` onwards."""
    return parts[max(0, bisect_right([d for d, _ in parts], since) - 1):]


def table(parts: list[tuple[date, list[str]]], days: pd.DatetimeIndex, columns) -> pd.DataFrame:
    """True where a company belonged to the group on that day."""
    out = pd.DataFrame(False, index=days, columns=columns)
    which = np.searchsorted(pd.DatetimeIndex([d for d, _ in parts]), days, side="right") - 1
    for n, (_, symbols) in enumerate(parts):
        out.loc[which == n, out.columns.intersection(symbols)] = True
    return out


def coverage(parts: list[tuple[date, list[str]]], close: pd.DataFrame, days: pd.DatetimeIndex) -> dict:
    """How complete the test is: names wanted, and those without any prices."""
    wanted = list(dict.fromkeys(s for _, symbols in parts for s in symbols))
    have = set(close.columns)
    which = np.searchsorted(pd.DatetimeIndex([d for d, _ in parts]), days, side="right") - 1
    total = sum(len(parts[k][1]) for k in which if k >= 0)
    priced = int((close.loc[days].notna() & table(parts, days, close.columns)).to_numpy().sum())
    return {"names": len(wanted), "missing": [s for s in wanted if s not in have], "left": [s for s in wanted if s in _file()["prices"]],
            "priced_pct": round(100 * priced / total, 1) if total else 0.0, "days": len(days), "by_value": bool(len(which)) and parts[max(0, int(which[0]))][0].year < 2018, "last_list": parts[-1][0].isoformat()}


def _frame(rows) -> pd.DataFrame:
    a = np.array(rows, dtype=float)
    f = pd.DataFrame(a[:, 1:], index=pd.DatetimeIndex([date.fromordinal(int(d)) for d in a[:, 0]]), columns=["open", "high", "low", "close", "volume"])
    return f[(f[["open", "high", "low", "close"]] > 0).all(axis=1)]


def repaired(symbol: str, f: pd.DataFrame | None) -> pd.DataFrame | None:
    """Yahoo's history with its missing or wrong early years taken from NSE."""
    rows = _file()["repairs"].get(symbol)
    if rows is None:
        return f
    ours = _frame(rows)
    if f is None or not len(f):
        return ours
    seam = ours.index[-1]
    later = f[f.index >= seam]
    if not len(later):
        return ours
    ours = ours[ours.index < later.index[0]].copy() if later.index[0] > seam else ours.copy()
    scale = float(later["close"].iloc[0]) / float(ours["close"].iloc[-1])
    ours[["open", "high", "low", "close"]] *= scale
    ours["volume"] /= scale
    if "adj" in f:
        ours["adj"] = ours["close"] * float(later["adj"].iloc[0] / later["close"].iloc[0])
    return pd.concat([ours[ours.index < later.index[0]], later])


def nifty(later: pd.Series) -> pd.Series:
    """NIFTY since 2007: an index fund's price until 2020, then the index itself."""
    a = np.array(_file()["nifty"], dtype=float)
    ours = pd.Series(a[:, 1], index=pd.DatetimeIndex([date.fromordinal(int(d)) for d in a[:, 0]]))
    both = ours.index.intersection(later.index)
    return pd.concat([ours[:both[-1]] * float(later[both[-1]] / ours[both[-1]]), later[later.index > both[-1]]])


def left_prices(symbols) -> dict[str, pd.DataFrame]:
    """Daily bars of companies no longer listed, already adjusted for splits."""
    out = {}
    for s in symbols:
        rows = _file()["prices"].get(s)
        if rows is not None:
            out[s] = _frame(rows)
    return out

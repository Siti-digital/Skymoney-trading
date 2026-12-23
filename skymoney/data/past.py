"""Which companies made up each size group in the past, so that a backtest can
include the ones that later shrank, merged or failed.

The lists are AMFI's official half-yearly rankings of listed companies by average
market value. They ship with the app as past.json.gz, together with prices of
companies that have since left NSE. tools/build_history.py rebuilds the file.
"""

from __future__ import annotations

import gzip
import json
from bisect import bisect_right
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

from ..paths import resource
from .universe import SIZE


@lru_cache(1)
def _file() -> dict:
    return json.loads(gzip.decompress(resource("data", "past.json.gz").read_bytes()))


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
            "priced_pct": round(100 * priced / total, 1) if total else 0.0, "last_list": parts[-1][0].isoformat()}


def left_prices(symbols) -> dict[str, pd.DataFrame]:
    """Daily bars of companies no longer listed, already adjusted for splits."""
    out = {}
    for s in symbols:
        rows = _file()["prices"].get(s)
        if rows:
            a = np.array(rows, dtype=float)
            f = pd.DataFrame(a[:, 1:], index=pd.DatetimeIndex([date.fromordinal(int(d)) for d in a[:, 0]]), columns=["open", "high", "low", "close", "volume"])
            out[s] = f[(f[["open", "high", "low", "close"]] > 0).all(axis=1)]
    return out

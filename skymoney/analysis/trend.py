"""Tells a steady fall from a price that keeps changing its mind.

SELL needs the first, AVOID is the second. The same code runs on the live scan
and in the tests written up in docs/experiments.md, so both mean the same thing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

STEADY = 0.30  # share of the last 20 days' movement that must point down
CHOPPY = 0.15  # over 60 days, at most this share of all movement led anywhere. With FLIPS it marks about one share in seven
FLIPS = 10  # crossings of the 20-day average in 60 days
SHORT_TURNOVER = 5e7  # a day trade must be easy to close: Rs 5 crore a day


def straightness(close: pd.DataFrame, days: int) -> pd.DataFrame:
    """Net move divided by all movement: +1 straight up, -1 straight down, 0 going nowhere."""
    return (close - close.shift(days)) / close.diff().abs().rolling(days).sum().replace(0, np.nan)


def crossings(close: pd.DataFrame, days: int = 60) -> pd.DataFrame:
    """How often the price changed sides of its 20-day average."""
    above = (close > close.rolling(20).mean()).astype(float).where(close.notna())
    return above.diff().abs().rolling(days, min_periods=days // 2).sum()


def falling(close: pd.DataFrame) -> pd.DataFrame:
    """Below a falling 20-day average, itself below a falling 50-day one, in a fairly straight line."""
    fast, slow = close.rolling(20).mean(), close.rolling(50).mean()
    return (close < fast) & (fast < slow) & (fast < fast.shift(10)) & (slow < slow.shift(10)) & (straightness(close, 20) <= -STEADY)


def erratic(close: pd.DataFrame) -> pd.DataFrame:
    """Two months of movement that led nowhere, crossing its own average again and again."""
    return (straightness(close, 60).abs() <= CHOPPY) & (crossings(close) >= FLIPS)


def day_moves(open_: pd.DataFrame, close: pd.DataFrame, rows: int = 250) -> dict:
    """What the day after a steady fall really did, from open to close, in this group."""
    move = (close / open_ - 1).clip(-0.2, 0.2).iloc[-rows:]
    before = falling(close).shift(1, fill_value=False).iloc[-rows:]
    after, usual = move.where(before).stack(), move.stack()
    n = len(after)
    if n < 30 or not len(usual):
        return {"mean": 0.0, "fell": None, "n": n}
    k = n / (n + 300)  # small samples lean on what is usual for the group
    return {"mean": float(k * after.mean() + (1 - k) * usual.mean()), "fell": float((after < 0).mean()), "n": n}

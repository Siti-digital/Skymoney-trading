"""Combines the strategies into one verdict, weighting each by its track record."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..data.prices import Panel
from .strategies import LIBRARY, compute, trendiness

HORIZON = 10  # trading days ahead that signals are judged on
REFIT = 63  # weights are re-estimated once a quarter


@dataclass
class Signals:
    scores: dict[str, pd.DataFrame]
    weights: dict[str, np.ndarray]  # per date, using only outcomes known by then
    tstat: dict[str, float]
    tilt: dict[str, pd.DataFrame]  # regime weighting
    bull: pd.DataFrame
    bear: pd.DataFrame
    hold: pd.DataFrame
    composite: pd.DataFrame


def forward_return(p: Panel, h=HORIZON) -> pd.DataFrame:
    """Return earned by buying at the NEXT open, as you really could."""
    return p.close.shift(-h) / p.open.shift(-1) - 1


def _daily_ic(score: pd.DataFrame, target: pd.DataFrame) -> pd.Series:
    """Information coefficient: each day's correlation of scores with what followed."""
    ok = score.notna() & target.notna()
    a, b = score.where(ok), target.where(ok)
    a, b = a.sub(a.mean(axis=1), axis=0), b.sub(b.mean(axis=1), axis=0)
    ic = (a * b).sum(axis=1) / np.sqrt((a ** 2).sum(axis=1) * (b ** 2).sum(axis=1)).replace(0, np.nan)
    return ic.where(ok.sum(axis=1) >= 8)


def _track_record(ic: np.ndarray, upto: int) -> float:
    """t-statistic of the IC from non-overlapping windows that ended by `upto`."""
    x = ic[:max(0, upto - HORIZON)][::-1][::HORIZON]
    x = x[~np.isnan(x)]
    if len(x) < 12:
        return 0.0
    return float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x)) + 1e-9))


def _weight(t: float) -> float:
    """Unproven strategies count once, proven up to twice, harmful ones not at all."""
    return float(np.clip(1 + t / 2, 0, 2))


def build(p: Panel, record: dict[str, float] | None = None) -> Signals:
    """`record` holds each strategy's track record from a larger group. Without it, they
    are judged on this table alone."""
    scores = compute(p)
    fwd = forward_return(p)
    trend = trendiness(p)
    n = len(p.close)
    weights, tstat, tilt = {}, {}, {}
    bull = bear = total = None
    for s in LIBRARY:
        if record:
            tstat[s.key] = record.get(s.key, 0.0)
            w = np.full(n, _weight(tstat[s.key]))
        else:
            ic = _daily_ic(scores[s.key], fwd).to_numpy()
            w = np.ones(n)
            for start in range(0, n, REFIT):
                w[start:start + REFIT] = _weight(_track_record(ic, start))
            tstat[s.key] = _track_record(ic, n)
            w[-1] = _weight(tstat[s.key])  # today may use everything known today
        weights[s.key] = w
        t = {"trend": 0.5 + trend, "reversion": 1.5 - trend}.get(s.family)
        tilt[s.key] = t if t is not None else pd.DataFrame(1.0, p.close.index, p.close.columns)
        vote = scores[s.key].notna() * tilt[s.key].mul(w, axis=0)
        x = scores[s.key].fillna(0)
        parts = (vote * x.clip(lower=0), vote * -x.clip(upper=0), vote)
        bull, bear, total = parts if bull is None else (bull + parts[0], bear + parts[1], total + parts[2])
    total = total.replace(0, np.nan)
    bull, bear = bull / total, bear / total
    return Signals(scores, weights, tstat, tilt, bull, bear, 1 - bull - bear, bull - bear)


@dataclass
class Calibration:
    """What actually happened after similar scores in the past."""
    edges: np.ndarray
    hit: np.ndarray
    mean: np.ndarray
    base: float
    samples: int

    def pack(self) -> dict:
        return {"edges": self.edges.tolist(), "hit": self.hit.tolist(), "mean": self.mean.tolist(), "base": self.base, "samples": self.samples}

    @classmethod
    def unpack(cls, x: dict) -> Calibration:
        return cls(np.array(x["edges"]), np.array(x["hit"]), np.array(x["mean"]), x["base"], x["samples"])

    def lookup(self, x: float) -> dict:
        """`lead` is how far shares with this score beat the average one. Costs and the
        market's own rise are the same for all of them, so neither is in it."""
        i = int(np.searchsorted(self.edges, x))
        return {"hit": float(self.hit[i]), "mean": float(self.mean[i]), "lead": float(self.mean[i] - self.mean.mean()), "base": self.base, "samples": self.samples}


def calibrate(p: Panel, sig: Signals, cost: float, bins=8, upto: int | None = None) -> Calibration:
    """`upto` limits it to outcomes already known on that day, for backtests."""
    end = None if upto is None else max(0, upto - HORIZON)
    fwd = (forward_return(p) - cost).to_numpy()[:end]
    x = sig.composite.to_numpy()[:end]
    start = min(260, len(x) // 3)
    rows = slice(start, None, 5)
    x, fwd = x[rows].ravel(), fwd[rows].ravel()
    ok = ~np.isnan(x) & ~np.isnan(fwd)
    x, fwd = x[ok], np.clip(fwd[ok], -0.4, 0.4)
    if len(x) < 200:
        base = float((fwd > 0).mean()) if len(x) else 0.5
        return Calibration(np.array([]), np.array([0.5]), np.array([0.0]), base, len(x))
    edges = np.unique(np.quantile(x, np.linspace(0, 1, bins + 1)[1:-1]))
    slot = np.searchsorted(edges, x)
    base_hit, base_mean = float((fwd > 0).mean()), float(fwd.mean())
    hit, mean = [], []
    for i in range(len(edges) + 1):
        f = fwd[slot == i]
        # Neighbouring days overlap, so real evidence is about a fifth of the row
        # count. Pull small samples toward the average.
        n = len(f) / 5
        k = n / (n + 60)
        hit.append(k * (f > 0).mean() + (1 - k) * base_hit if len(f) else base_hit)
        mean.append(k * f.mean() + (1 - k) * base_mean if len(f) else base_mean)
    return Calibration(edges, np.array(hit), np.array(mean), base_hit, len(x))


def buy_share(bull, bear):
    """The buy side's share of the votes that took a side, for one share or a whole
    table. The small constant stops one lone vote reading as 100%."""
    return (bull + 0.04) / (bull + bear + 0.08)


def split_votes(bull: float, bear: float) -> tuple[int, int]:
    """Buy against sell, in whole percent, for a stock you do not own."""
    if math.isnan(bull) or math.isnan(bear):
        return 50, 50
    buy = round(100 * buy_share(bull, bear))
    return buy, 100 - buy


def three_way(bull: float, bear: float, hold: float, extra_sell=0.0, extra_hold=0.0) -> tuple[int, int, int]:
    """Buy / hold / sell for a stock you own, after position-specific pressure."""
    if math.isnan(bull):
        bull, bear, hold = 0.0, 0.0, 1.0
    b, h, s = bull * (1 - extra_sell), hold * 0.6 + extra_hold, bear + extra_sell
    t = b + h + s
    buy, sell = round(100 * b / t), round(100 * s / t)
    return buy, 100 - buy - sell, sell


def votes(sig: Signals, symbol: str) -> list[dict]:
    out = []
    for s in LIBRARY:
        x = sig.scores[s.key][symbol].iloc[-1]
        out.append({"key": s.key, "label": s.label, "family": s.family, "idea": s.idea,
                    "score": None if pd.isna(x) else round(float(x), 3),
                    "weight": round(float(sig.weights[s.key][-1] * sig.tilt[s.key][symbol].iloc[-1]), 2),
                    "record": round(sig.tstat[s.key], 2)})
    return out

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
ENOUGH_DAYS = 30  # separate stretches of time at which a measured lead counts for half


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


def _track_record(ic: np.ndarray, upto: int, h: int = HORIZON) -> float:
    """t-statistic of the IC from non-overlapping windows that ended by `upto`. Windows can
    be laid out in `h` ways, starting one day later each time. One layout alone made the
    weights jump from evening to evening, so this is the average of all of them."""
    known = ic[:max(0, upto - h)][::-1]
    rows = math.ceil(len(known) / h)
    if rows < 12:
        return 0.0
    x = np.concatenate([known, np.full(rows * h - len(known), np.nan)]).reshape(rows, h)
    n = (~np.isnan(x)).sum(axis=0)
    x = x[:, n >= 12]
    if not x.shape[1]:
        return 0.0
    return float((np.nanmean(x, axis=0) / (np.nanstd(x, axis=0, ddof=1) / np.sqrt(n[n >= 12]) + 1e-9)).mean())


def _weight(t: float) -> float:
    """Unproven strategies count once, proven up to twice, harmful ones not at all."""
    return float(np.clip(1 + t / 2, 0, 2))


def build(p: Panel, record: dict[str, float] | None = None, ahead: int = HORIZON) -> Signals:
    """`record` holds each strategy's track record from a larger group. Without it, they
    are judged on this table alone. `ahead` is how many rows ahead they are judged on."""
    refit = max(REFIT, ahead)
    scores = compute(p)
    fwd = forward_return(p, ahead)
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
            for start in range(0, n, refit):
                w[start:start + refit] = _weight(_track_record(ic, start, ahead))
            tstat[s.key] = _track_record(ic, n, ahead)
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
    lead: np.ndarray  # how far shares with such a score beat the others on the same days

    def pack(self) -> dict:
        return {"edges": self.edges.tolist(), "hit": self.hit.tolist(), "mean": self.mean.tolist(), "base": self.base, "samples": self.samples, "lead": self.lead.tolist()}

    @classmethod
    def unpack(cls, x: dict) -> Calibration:
        return cls(np.array(x["edges"]), np.array(x["hit"]), np.array(x["mean"]), x["base"], x["samples"], np.array(x["lead"]))

    def lookup(self, x: float) -> dict:
        """`lead` is how far shares with this score beat the average one. Costs and the
        market's own rise are the same for all of them, so neither is in it."""
        i = int(np.searchsorted(self.edges, x))
        return {"hit": float(self.hit[i]), "mean": float(self.mean[i]), "lead": float(self.lead[i]), "base": self.base, "samples": self.samples}


def calibrate(p: Panel, sig: Signals, cost: float, bins=8, upto: int | None = None, ahead: int = HORIZON) -> Calibration:
    """`upto` limits it to outcomes already known on that day, for backtests.

    Shares are compared only with the others on the same day: otherwise a score that is
    common on good market days looks clever without picking anything. Evidence is counted in
    days and not in shares, because a hundred shares that fall together are one event."""
    end = None if upto is None else max(0, upto - ahead)
    fwd = (forward_return(p, ahead) - cost).to_numpy()[:end]
    x = sig.composite.to_numpy()[:end]
    start = min(260, len(x) // 3)
    step = max(5, ahead // 2)
    x, fwd = x[start::step], np.clip(fwd[start::step], -0.4, 0.4)
    ok = ~np.isnan(x) & ~np.isnan(fwd)
    count = np.maximum(ok.sum(axis=1, keepdims=True), 1)
    over = (fwd - np.where(ok, fwd, 0).sum(axis=1, keepdims=True) / count)[ok]
    won = ((fwd > 0) - (ok & (fwd > 0)).sum(axis=1, keepdims=True) / count)[ok]
    day = np.broadcast_to(np.arange(len(x))[:, None], x.shape)[ok]
    x, fwd = x[ok], fwd[ok]
    if len(x) < 200:
        base = float((fwd > 0).mean()) if len(x) else 0.5
        return Calibration(np.array([]), np.array([0.5]), np.array([0.0]), base, len(x), np.array([0.0]))
    edges = np.unique(np.quantile(x, np.linspace(0, 1, bins + 1)[1:-1]))
    slot = np.searchsorted(edges, x)
    base_hit, base_mean = float((fwd > 0).mean()), float(fwd.mean())
    hit, lead = [], []
    for i in range(len(edges) + 1):
        mine = slot == i
        n = len(np.unique(day[mine])) * min(1.0, step / ahead)  # separate stretches of time
        k = n / (n + ENOUGH_DAYS)  # little evidence is pulled toward no lead at all
        hit.append(base_hit + (k * won[mine].mean() if n else 0.0))
        lead.append(k * over[mine].mean() if n else 0.0)
    return Calibration(edges, np.array(hit), base_mean + np.array(lead), base_hit, len(x), np.array(lead))


SIDE = 0.1  # a score further from zero than this counts as taking a side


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


def gauge(said: list[dict]) -> dict:
    """What the speedometers show, from the list that votes() gives: the buy share within each
    family of strategies, with the weights of the main vote, and how many took a side. It is
    for the eye only. Nothing in the engine reads it."""
    out: dict = {"for": sum(1 for v in said if (v["score"] or 0) > SIDE), "against": sum(1 for v in said if (v["score"] or 0) < -SIDE), "of": len(said)}
    for family in ("trend", "reversion", "flow"):
        mine = [v for v in said if v.get("family") == family and v["score"] is not None and v["weight"] > 0]
        total = sum(v["weight"] for v in mine)
        bull, bear = (sum(v["weight"] * max(0.0, way * v["score"]) for v in mine) / total if total else math.nan for way in (1, -1))
        out[family] = split_votes(bull, bear)[0] if total else None
    return out


def votes(sig: Signals, symbol: str) -> list[dict]:
    out = []
    for s in LIBRARY:
        x = sig.scores[s.key][symbol].iloc[-1]
        out.append({"key": s.key, "label": s.label, "family": s.family, "idea": s.idea,
                    "score": None if pd.isna(x) else round(float(x), 3),
                    "weight": round(float(sig.weights[s.key][-1] * sig.tilt[s.key][symbol].iloc[-1]), 2),
                    "record": round(sig.tstat[s.key], 2)})
    return out

"""Replays history one day at a time, with real costs and no peeking.

Signals from day t trade at the open of day t+1. Strategy weights at any date
come only from outcomes already known then. If a day touches both stop and
target, the stop is assumed. What it cannot remove is survivorship bias: today's
index members are partly there because they did well.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
import pandas as pd

from .analysis.ensemble import Signals
from .analysis.strategies import BY_KEY, LIBRARY, atr
from .broker.costs import charges
from .data.prices import Panel

WARMUP = 260
N = NormalDist()


@dataclass(frozen=True)
class Rules:
    capital: float = 1_000_000
    enter: float = 0.70  # buy share of the vote needed
    max_positions: int = 10
    risk_pct: float = 1.0
    max_pct: float = 15.0
    stop_atr: float = 2.5
    target_r: float = 2.0
    max_days: int = 30
    slippage_bps: float = 10.0
    kind: str = "equity"


def run(p: Panel, conviction: pd.DataFrame, rules: Rules) -> dict:
    """`conviction` is a 0..1 buy share per date and symbol."""
    o, h, l, c = (x.to_numpy() for x in (p.open, p.high, p.low, p.close))
    unit, turnover = atr(p).to_numpy(), (p.close * p.volume).rolling(20).mean().to_numpy()
    score, dates, names = conviction.to_numpy(), p.close.index, p.symbols
    slip, n = rules.slippage_bps / 1e4, len(dates)
    start = min(WARMUP, n // 2)
    cash, open_, trades = rules.capital, {}, []
    curve = np.empty(n - start)
    invested_days = 0

    def close(j, price, day, why):
        nonlocal cash
        t = open_.pop(j)
        value = t["qty"] * price
        fee = charges(rules.kind, "SELL", "CNC", value)
        cash += value - fee
        pnl = value - fee - t["cost"]
        trades.append({"symbol": names[j], "opened": dates[t["day"]].date().isoformat(), "closed": dates[day].date().isoformat(), "days": day - t["day"],
                       "entry": round(t["price"], 2), "exit": round(price, 2), "qty": t["qty"], "pnl": round(pnl, 2),
                       "pct": round(100 * pnl / t["cost"], 2), "r": round(pnl / t["risk"], 2), "why": why})

    for t in range(start, n):
        equity_open = cash + sum(x["qty"] * (o[t, j] if o[t, j] > 0 else x["mark"]) for j, x in open_.items())
        # 1. planned exits at the open, then entries decided last night
        for j in [j for j, x in open_.items() if x["leave"]]:
            if o[t, j] > 0:
                close(j, o[t, j] * (1 - slip), t, open_[j]["leave"])
        row = score[t - 1]
        if len(open_) < rules.max_positions:
            for j in np.argsort(-np.nan_to_num(row, nan=-1)):
                if not row[j] >= rules.enter or len(open_) >= rules.max_positions:
                    break
                price, a = o[t, j] * (1 + slip), unit[t - 1, j]
                if j in open_ or not price > 0 or not a > 0:
                    continue
                stop = price - rules.stop_atr * a
                if stop <= 0:
                    continue
                qty = int(min(equity_open * rules.risk_pct / 100 / (price - stop), equity_open * rules.max_pct / 100 / price, cash / (price * 1.003),
                              0.01 * np.nan_to_num(turnover[t - 1, j]) / price))
                if qty < 1:
                    continue
                cost = qty * price + charges(rules.kind, "BUY", "CNC", qty * price)
                cash -= cost
                open_[j] = {"qty": qty, "price": price, "cost": cost, "stop": stop, "target": price + rules.target_r * (price - stop), "day": t,
                            "risk": qty * (price - stop), "leave": "", "mark": price}
        # 2. the day itself: stop before target
        for j in list(open_):
            x = open_[j]
            if not c[t, j] > 0:
                continue
            if l[t, j] <= x["stop"]:
                close(j, min(x["stop"], o[t, j] if t > x["day"] else x["stop"]) * (1 - slip), t, "Stop loss")
            elif h[t, j] >= x["target"]:
                close(j, max(x["target"], o[t, j] if t > x["day"] else x["target"]) * (1 - slip), t, "Target")
            else:
                x["mark"] = c[t, j]
                if t - x["day"] >= rules.max_days:
                    x["leave"] = "Time limit"
                elif score[t, j] < 0.35:
                    x["leave"] = "Signal turned"
        invested_days += bool(open_)
        curve[t - start] = cash + sum(x["qty"] * x["mark"] for x in open_.values())
    for j in list(open_):
        close(j, open_[j]["mark"] * (1 - slip), n - 1, "End of test")
    curve[-1] = cash

    days = dates[start:]
    bench = p.index.iloc[start:].to_numpy()
    basket = (p.close.iloc[start:].pct_change().mean(axis=1).fillna(0) + 1).cumprod().to_numpy() * rules.capital
    return {"stats": stats(curve, trades, rules.capital, days), "index_stats": stats(bench / bench[0] * rules.capital, [], rules.capital, days),
            "basket_stats": stats(basket, [], rules.capital, days), "trades": trades, "exposure": round(100 * invested_days / len(curve)),
            "curve": [[d.date().isoformat(), round(float(v)), round(float(b / bench[0] * rules.capital)), round(float(k))]
                      for d, v, b, k in zip(days, curve, bench, basket)]}


def stats(curve: np.ndarray, trades: list, capital: float, days) -> dict:
    r = np.diff(np.concatenate([[capital], curve])) / np.concatenate([[capital], curve[:-1]])
    years = max((days[-1] - days[0]).days / 365.25, 0.1)
    vol = r.std(ddof=1)
    down = math.sqrt(np.mean(np.minimum(r, 0) ** 2))
    pnl = np.array([t["pnl"] for t in trades])
    won, lost = pnl[pnl > 0].sum(), -pnl[pnl <= 0].sum()
    fall = float((curve / np.maximum.accumulate(np.maximum(curve, 1e-9)) - 1).min())
    daily_rf = 0.065 / 252
    return {"cagr": round(100 * ((max(curve[-1], 1) / capital) ** (1 / years) - 1), 1), "total": round(100 * (curve[-1] / capital - 1), 1),
            "sharpe": round(float((r.mean() - daily_rf) / vol * math.sqrt(252)), 2) if vol > 0 else 0.0,
            "sortino": round(float((r.mean() - daily_rf) / down * math.sqrt(252)), 2) if down > 0 else 0.0,
            "fall": round(100 * fall, 1), "trades": len(trades), "win_rate": round(100 * float((pnl > 0).mean()), 1) if len(pnl) else None,
            "profit_factor": round(float(won / lost), 2) if lost > 0 else None, "avg_r": round(float(np.mean([t["r"] for t in trades])), 2) if trades else None,
            "avg_days": round(float(np.mean([t["days"] for t in trades])), 1) if trades else None, "_r": r, "years": round(years, 1)}


def confidence(r: np.ndarray, tries: int, spread: float) -> float:
    """Deflated Sharpe ratio (Bailey and Lopez de Prado): the chance the edge over
    a fixed deposit is real, given how many strategies were tried to find it."""
    r = r - 0.065 / 252
    n, sd = len(r), r.std(ddof=1)
    if n < 60 or sd <= 0:
        return 0.0
    sr = r.mean() / sd
    z = (r - r.mean()) / sd
    skew, kurt = float((z ** 3).mean()), float((z ** 4).mean())
    luck = 0.0
    if tries > 1:
        g = 0.5772156649
        luck = spread * ((1 - g) * N.inv_cdf(1 - 1 / tries) + g * N.inv_cdf(1 - 1 / (tries * math.e)))
    var = max(1e-9, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2)
    return N.cdf((sr - luck) * math.sqrt(n - 1) / math.sqrt(var))


def combined_conviction(sig: Signals) -> pd.DataFrame:
    return (sig.bull + 0.04) / (sig.bull + sig.bear + 0.08)


def lab(p: Panel, sig: Signals, rules: Rules, progress=None) -> dict:
    """The combined engine, then every strategy alone, under identical rules."""
    main = run(p, combined_conviction(sig), rules)
    rows, results = [], {}
    for i, s in enumerate(LIBRARY):
        # One strategy alone: a score of +0.4 or better counts as a buy.
        solo = 0.5 + sig.scores[s.key] / 2
        results[s.key] = run(p, solo, rules)
        if progress:
            progress(i + 1, len(LIBRARY))
    sharpes = [x["stats"]["sharpe"] / math.sqrt(252) for x in results.values()]
    spread, tries = float(np.std(sharpes)), len(LIBRARY) + 1
    for key, x in results.items():
        st = x["stats"]
        rows.append({"key": key, "label": BY_KEY[key].label, "family": BY_KEY[key].family, "confidence": round(100 * confidence(st.pop("_r"), tries, spread)), **st})
    main["stats"]["confidence"] = round(100 * confidence(main["stats"].pop("_r"), tries, spread))
    for k in ("index_stats", "basket_stats"):
        main[k].pop("_r")
    main["lab"] = sorted(rows, key=lambda r: -r["sharpe"])
    main["trades"] = main["trades"][::-1][:200]
    return main

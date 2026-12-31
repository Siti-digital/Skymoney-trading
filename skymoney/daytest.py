"""The backtest of the Intraday mood: buy in the morning, sell the same day.

Each evening the strategies vote on that day's 15-minute candles. The strongest Buys are
bought at 9:30 the next morning and sold at their stop, at their target or at 3:15 pm. If a
candle touches both stop and target, the stop is assumed. Weights, hit rates and plans use
only what was known the evening before. The history is short, weeks and not years, so this
shows what such trading costs and how it feels. It cannot prove that it works.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .analysis import ensemble, locks, plan, ranges, trailing, trend
from .analysis.strategies import BY_KEY, LIBRARY, atr
from .backtest import HISTORY, Rules, combined_conviction
from .broker.costs import charges, round_trip
from .data.prices import Panel

VIEW = ranges.RANGES[ranges.MOODS["intraday"]]
IN, OUT = 9 * 60 + 30, 15 * 60 + 15
WARM = 15  # sessions the strategies read before the first trade
REFIT = 5  # hit rates are measured again once a week
LEAST = 20  # sessions of trading below which there is nothing to report


class Days:
    """The candle table cut into sessions, and the plan for any share on any of them."""

    def __init__(self, p: Panel, daily: Panel, sig: ensemble.Signals, rules: Rules):
        self.p, self.daily, self.sig, self.rules = p, daily, sig, rules
        minute, day = p.close.index.hour * 60 + p.close.index.minute, p.close.index.normalize()
        self.days = []  # (date, last row of the evening before, first row to buy at, row after the last)
        rows = pd.Series(np.arange(len(day)), index=day)
        last = None
        for d, r in rows.groupby(level=0):
            inside = [i for i in r.tolist() if IN <= minute[i] < OUT]
            if last is not None and len(inside) > 5:
                self.days.append((d, last, inside[0], inside[-1] + 1))
            last = r.iloc[-1]
        self.days = self.days[WARM:]
        self.cost = round_trip(rules.kind, "MIS", 50_000, rules.slippage_bps)
        self.composite, self.frames, self.calib, self.made = sig.composite.fillna(0).to_numpy(), {}, {}, {}
        unit = atr(daily)
        self.unit, self.turnover = unit, (daily.close * daily.volume).rolling(20).mean()

    def before(self, table: pd.DataFrame, d) -> np.ndarray:
        """The newest daily row that was finished before day `d`."""
        k = table.index.searchsorted(d) - 1
        return table.iloc[k].reindex(self.p.symbols).to_numpy() if k >= 0 else np.full(len(self.p.symbols), np.nan)

    def barred(self, rules: Rules) -> pd.DataFrame:
        """Shares not to be bought, as known each evening from the daily prices."""
        d = self.daily
        return pd.DataFrame(locks.no_buy(locks.table(d.open, d.high, d.low, d.close), rules.after, rules.after_up).astype(float), d.close.index, d.close.columns)

    def plan(self, n: int, j: int, short: bool = False) -> dict | None:
        if (n, j, short) not in self.made:
            d, evening, *_ = self.days[n]
            week, s = n - n % REFIT, self.p.symbols[j]
            if week not in self.calib:
                self.calib[week] = ensemble.calibrate(self.p, self.sig, self.cost, upto=self.days[week][1] + 1, ahead=VIEW.ahead)
            if s not in self.frames:
                self.frames[s] = self.daily.frame(s)
            f = self.frames[s]
            f = f.iloc[:f.index.searchsorted(d)].iloc[-HISTORY:]
            lead = self.calib[week].lookup(float(self.composite[evening, j]))["lead"]
            if not len(f):
                made = None
            elif short:  # exactly as a share's page works it out
                price = float(f["close"].iloc[-1])
                made = plan.make_short(f, s, price, lead, self.cost, plan.levels(f, price), self.rules.futures)
            else:
                made = plan.make(f, s, float(f["close"].iloc[-1]), VIEW.style, lead * ensemble.HORIZON / VIEW.days, self.cost, paths=self.rules.futures)
            self.made[n, j, short] = made
        return self.made[n, j, short]


def run(days: Days, score: np.ndarray, rules: Rules, slippage: float, live: bool = True, paying: bool = False, progress=None, short: bool = False) -> dict:
    """`short` sells in the morning and buys back the same day: `score` is then the share of sell votes.
    `live` uses the plans of the app, otherwise the stop and target are fixed distances.
    `paying` buys only what its own plan expects to end above zero after costs."""
    p, slip, names, way = days.p, slippage / 1e4, days.p.symbols, -1 if short else 1
    barred, closes, waited = days.barred(rules) if rules.limits else None, days.daily.close, 0
    o, h, l, c = (x.to_numpy() for x in (p.open, p.high, p.low, p.close))
    cash, curve, trades, costs, gross = rules.capital, [], [], 0.0, []
    for n, (d, evening, first, end) in enumerate(days.days):
        if progress:
            progress(n, len(days.days))
        row, start, free, taken = score[evening], cash, cash, 0
        unit, turnover = days.before(days.unit, d), days.before(days.turnover, d)
        if rules.limits:
            no = days.before(barred, d) == 1
            low_shut, high_shut = shut(h[first:end], l[first:end], c[first:end], days.before(closes, d))
            full = high_shut[0]
        for j in np.argsort(-np.nan_to_num(row, nan=-1)):
            if not row[j] >= rules.enter or taken >= rules.max_positions:
                break
            price = o[first, j] * (1 + way * slip)
            if short and (not turnover[j] >= trend.SHORT_TURNOVER or price < 20):  # hard to buy back, or a penny stock
                continue
            if not price > 0 or not unit[j] > 0 or rules.limits and (no[j] or full[j]):
                continue
            if live:
                made = days.plan(n, j, short)
                if not made or paying and made["ev_pct"] <= 0:
                    continue
                stop, target = made["stop"], made["target"]
            else:
                stop, target = price - way * 0.6 * unit[j], price + way * 0.9 * unit[j]
            if not way * stop < way * price < way * target:  # it opened beyond the plan
                continue
            qty = int(min(start * rules.risk_pct / 100 / abs(price - stop), start * rules.max_pct / 100 / price, free / (price * 1.003), 0.01 * np.nan_to_num(turnover[j]) / price))
            if qty < 1:
                continue
            why, out, k, risk_at, best, rides = "3:15 pm", c[end - 1, j], end - 1, stop, price, False
            for i in range(first, end):
                if rules.limits and (high_shut if short else low_shut)[i - first, j]:  # nobody is on the other side now, not even at the stop
                    continue
                if (h[i, j] >= stop) if short else (l[i, j] <= stop):
                    why, out, k = "Past the target" if rides else "Stop loss" if stop == risk_at else "Trailing stop", way * min(way * stop, way * o[i, j]) if i > first else stop, i
                    break
                best = way * max(way * best, way * (l if short else h)[i, j])  # it follows only candles that are over
                if not rides and ((l[i, j] <= target) if short else (h[i, j] >= target)):
                    if rules.ride_gap and trailing.early(i - first, end - first) and way * c[i, j] > way * target:
                        rides, stop = True, trailing.ride(way, price, risk_at, best, stop, target, rules.ride_gap, rules.ride_room)
                        continue
                    why, out, k = "Target", way * max(way * target, way * o[i, j]) if i > first else target, i
                    break
                stop = trailing.ride(way, price, risk_at, best, stop, target, rules.ride_gap, rules.ride_room) if rides else trailing.follow(way, price, risk_at, best, stop, rules.trail_start, rules.trail_gap)
            if rules.limits and why == "3:15 pm" and (high_shut if short else low_shut)[-1, j]:  # still locked when the day ends: it is closed the next morning
                later = o[end:, j]
                out, why, waited = next((x for x in later if x > 0), out), "Locked, closed the next day", waited + 1
            raw, out = out, out * (1 - way * slip)
            fee = charges(rules.kind, "SELL" if short else "BUY", "MIS", qty * price) + charges(rules.kind, "BUY" if short else "SELL", "MIS", qty * out)
            pnl = way * qty * (out - price) - fee
            free -= qty * price * 1.003
            cash, taken = cash + pnl, taken + 1
            costs += fee + qty * abs(price - o[first, j]) + qty * abs(raw - out)
            gross.append(way * (raw / o[first, j] - 1))
            trades.append({"symbol": names[j], "day": d.date().isoformat(), "at": p.close.index[k].strftime("%H:%M"), "entry": round(price, 2), "exit": round(out, 2), "qty": qty,
                           "pnl": round(pnl, 2), "pct": round(100 * pnl / (qty * price), 2), "why": why})
        curve.append(cash)
    return {"stats": stats(np.array(curve), trades, rules.capital, gross, costs), "trades": trades, "values": np.array(curve), "waited": waited}


def shut(h: np.ndarray, l: np.ndarray, c: np.ndarray, before: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Candles of one day in which a share stood still at its daily limit: at the bottom, and at the top."""
    with np.errstate(invalid="ignore", divide="ignore"):
        move, still = c / before - 1, h - l <= locks.HAIR * c
        size = locks._at_limit(np.abs(move), np.broadcast_to(before, c.shape), 0.0)
    return still & size & (move < 0), still & size & (move > 0)


def stats(curve: np.ndarray, trades: list, capital: float, gross=(), costs: float = 0.0) -> dict:
    whole = np.concatenate([[capital], curve])
    pnl = np.array([t["pnl"] for t in trades])
    won, lost, moves = pnl[pnl > 0].sum(), -pnl[pnl <= 0].sum(), np.diff(whole) / whole[:-1]
    return {"total": round(100 * (whole[-1] / capital - 1), 1), "fall": round(100 * float((whole / np.maximum.accumulate(whole) - 1).min()), 1), "trades": len(trades),
            "win_rate": round(100 * float((pnl > 0).mean()), 1) if len(pnl) else None, "profit_factor": round(float(won / lost), 2) if lost > 0 else None,
            "avg_pct": round(float(np.mean([t["pct"] for t in trades])), 2) if trades else None, "gross_pct": round(100 * float(np.mean(gross)), 2) if len(gross) else None,
            "good_days": round(100 * float((moves > 0).mean())), "costs": round(100 * costs / capital, 1)}


def lab(p: Panel, daily: Panel, sig: ensemble.Signals, rules: Rules, progress=None) -> dict:
    days = Days(p, daily, sig, rules)
    if len(days.days) < LEAST:
        raise RuntimeError(f"Only {len(days.days)} days of 15-minute candles are left to test after the strategies have warmed up. Skymoney keeps every candle it downloads, so try again in a few weeks")
    vote, slip = combined_conviction(sig).to_numpy(), rules.slippage_bps
    main = run(days, vote, rules, slip, progress=progress)
    out = {"mood": "intraday", "days": len(days.days), "stats": main["stats"], "stress_stats": run(days, vote, rules, 2 * slip)["stats"], "paying_stats": run(days, vote, rules, slip, paying=True)["stats"],
           "trades": main["trades"][::-1][:200], "waited": main["waited"], "stops": {k: sum(t["why"] == k for t in main["trades"]) for k in ("Target", "Stop loss", "Trailing stop", "Past the target", "3:15 pm")}}
    down = run(days, 1 - vote, rules, slip, short=True)  # short sales, kept apart from the Buys
    out["shorts"] = {"stats": down["stats"], "stress_stats": run(days, 1 - vote, rules, 2 * slip, short=True)["stats"], "paying_stats": run(days, 1 - vote, rules, slip, paying=True, short=True)["stats"], "waited": down["waited"],
                     "stops": {k: sum(t["why"] == k for t in down["trades"]) for k in ("Target", "Stop loss", "Trailing stop", "Past the target", "3:15 pm")}, "values": [round(float(x)) for x in down["values"]]}
    first, last = days.days[0][2], np.array([end - 1 for *_, end in days.days])
    group = p.close.iloc[last].div(p.open.iloc[first]).mean(axis=1).to_numpy() * rules.capital
    index = p.index.iloc[last].to_numpy() / p.index.iloc[days.days[0][1]] * rules.capital
    out["index_stats"], out["basket_stats"] = stats(index, [], rules.capital), stats(group, [], rules.capital)
    out["curve"] = [[d.date().isoformat(), round(float(a)), round(float(b)), round(float(g))] for (d, *_), a, b, g in zip(days.days, main["values"], index, group)]
    alone = []
    for i, s in enumerate(LIBRARY):  # one strategy alone: a score of +0.4 or better counts as a buy, as in the long backtest
        alone.append({"key": s.key, "label": BY_KEY[s.key].label, **run(days, (0.5 + sig.scores[s.key] / 2).to_numpy(), rules, slip, live=False)["stats"]})
        if progress:
            progress(i + 1, len(LIBRARY))
    out["lab"] = sorted(alone, key=lambda r: -r["total"])
    return out

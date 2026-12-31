"""Replays history one day at a time, with real costs and no peeking.

Signals from day t trade at the open of day t+1. Strategy weights at any date
come only from outcomes already known then. If a day touches both stop and
target, the stop is assumed. Stops, targets and time limits come from the same
code as the live plan. A stock can be bought only while it belongs to the group
(Panel.member), and one that stops trading is sold at its last price.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from statistics import NormalDist

import numpy as np
import pandas as pd

from .analysis import locks, plan, trailing
from .analysis.ensemble import REFIT, Signals, buy_share, calibrate
from .analysis.strategies import BY_KEY, LIBRARY, atr
from .broker.costs import CASH_RATE, CASH_TAX, charges, income_tax, round_trip
from .data.prices import Panel

WARMUP = 260
LEAVE = 0.35  # a holding is sold when the buy share of its votes falls below this
HISTORY = 330  # days of prices the live plan looks at
TRIES = 205  # rule variations tried while building the engine, by the diary's own count (docs/experiments.md, tests 8 and 13)
N = NormalDist()


@dataclass(frozen=True)
class Rules:
    capital: float = 1_000_000
    enter: float = 0.70  # buy share of the vote needed
    max_positions: int = 10
    risk_pct: float = 1.0
    max_pct: float = 15.0
    exits: str = "fixed"  # or a key of plan.EVERY: use the live plan for that holding time
    futures: int = plan.PATHS  # simulated futures behind each live plan
    stop_atr: float = 2.5
    target_r: float = 2.0
    max_days: int = 30
    slippage_bps: float = 10.0
    kind: str = "equity"
    limits: bool = True  # a share locked at its daily limit cannot be sold, and is not bought for a while after
    after: int = locks.AFTER
    after_up: int = locks.AFTER_UP
    trail_start: float = 1.0  # the stop begins to follow at this profit, counted in distances to the first stop
    trail_gap: float = 0.0  # and stays this far behind the best price. 0: it does not follow
    ride_gap: float = 0.0  # after a target reached early, the stop goes to the target and then stays this far behind. 0: sell at the target
    ride_room: float = 0.0  # how far below the target that stop begins, in the same distances
    close_line: float = 0.0  # the stop counts only at the close, and the share is sold the next morning. An emergency line this far below the entry still sells at once. 0: every touch counts


def first_day(n: int) -> int:
    """Row where trading starts: after a year of history when there is enough."""
    return WARMUP if n >= WARMUP + 40 else n // 2


class Planner:
    """The live trade plan, worked out with only what was known the evening before."""

    def __init__(self, p: Panel, sig: Signals, rules: Rules):
        self.p, self.sig, self.style, self.cost = p, sig, rules.exits, round_trip(rules.kind, "CNC", 50_000, rules.slippage_bps)
        self.composite, self.close = sig.composite.fillna(0).to_numpy(), p.close.to_numpy()
        self.paths, self.history = rules.futures, max(HISTORY, 2 * plan.EVERY[rules.exits].days + 10)
        self.frames, self.edges, self.done = {}, {}, {}

    def __call__(self, t: int, j: int) -> tuple[float, float, int] | None:
        """(stop, target, longest hold) for buying stock j on the morning of day t."""
        if (t, j) not in self.done:
            self.done[t, j] = self._make(t, j)
        return self.done[t, j]

    def _make(self, t, j):
        symbol, quarter = self.p.symbols[j], t - t % REFIT
        if j not in self.frames:
            self.frames[j] = self.p.frame(symbol)
        if quarter not in self.edges:
            self.edges[quarter] = calibrate(self.p, self.sig, self.cost, upto=quarter)
        f = self.frames[j]
        f = f.iloc[:f.index.searchsorted(self.p.close.index[t])].iloc[-self.history:]
        edge = self.edges[quarter].lookup(float(self.composite[t - 1, j]))["lead"]
        made = plan.make(f, symbol, float(self.close[t - 1, j]), self.style, edge, self.cost, paths=self.paths)
        # The live screen says WATCH, not BUY, when costs eat the expected gain.
        return (made["stop"], made["target"], made["max_days"]) if made and made["ev_pct"] > 0 else None


def run(p: Panel, conviction: pd.DataFrame, rules: Rules, planner: Planner | None = None, progress=None) -> dict:
    """`conviction` is a 0..1 buy share per date and symbol."""
    if rules.exits != "fixed" and planner is None:
        raise ValueError("Live exits need a planner")
    o, h, l, c = (x.to_numpy() for x in (p.open, p.high, p.low, p.close))
    unit, turnover = atr(p).to_numpy(), (p.close * p.volume).rolling(20).mean().to_numpy()
    score, dates, names = conviction.to_numpy(), p.close.index, p.symbols
    slip, n = rules.slippage_bps / 1e4, len(dates)
    start = first_day(n)
    cash, open_, trades = rules.capital, {}, []
    curve, idle = np.empty(n - start), np.empty(n - start)
    invested = costs = 0.0
    paid = p.dividend.to_numpy() if p.dividend is not None else np.zeros(c.shape)
    member = p.member.to_numpy() if p.member is not None else np.ones(c.shape, bool)
    shut = locks.table(o, h, l, c) if rules.limits else None
    barred = locks.no_buy(shut, rules.after, rules.after_up) if shut else None
    waited = set()  # sales that had to wait for a day on which the share could be sold

    def stopped(x):
        return "Past the target" if x["hit"] else "Trailing stop" if x["stop"] > x["first"] else "Stop loss"

    def close(j, price, day, why):
        nonlocal cash, costs
        t = open_.pop(j)
        value = t["qty"] * price
        fee = charges(rules.kind, "SELL", "CNC", value)
        cash += value - fee
        costs += fee + value * slip / (1 - slip)
        pnl = value - fee - t["cost"] + t["dividends"]
        trades.append({"symbol": names[j], "opened": dates[t["day"]].date().isoformat(), "closed": dates[day].date().isoformat(), "days": day - t["day"],
                       "entry": round(t["price"], 2), "exit": round(price, 2), "qty": t["qty"], "pnl": round(pnl, 2),
                       "pct": round(100 * pnl / t["cost"], 2), "r": round(pnl / t["risk"], 2), "why": why})

    for t in range(start, n):
        if progress and t % 10 == 0:
            progress(t - start, n - start)
        for j, x in open_.items():  # held overnight, so the dividend is yours
            cash += x["qty"] * paid[t, j]
            x["dividends"] += x["qty"] * paid[t, j]
        equity_open = cash + sum(x["qty"] * (o[t, j] if o[t, j] > 0 else x["mark"]) for j, x in open_.items())
        # 1. planned exits at the open, then entries decided last night
        for j in [j for j, x in open_.items() if x["leave"]]:
            if shut and shut["down"][t, j]:
                waited.add((j, open_[j]["day"]))
            elif o[t, j] > 0:
                close(j, o[t, j] * (1 - slip), t, open_[j]["leave"])
        row = score[t - 1]
        if len(open_) < rules.max_positions:
            for j in np.argsort(-np.nan_to_num(row, nan=-1)):
                if not row[j] >= rules.enter or len(open_) >= rules.max_positions:
                    break
                price, a = o[t, j] * (1 + slip), unit[t - 1, j]
                if shut and (barred[t - 1, j] or shut["full"][t, j]):  # nobody would sell it at this price
                    continue
                if j in open_ or not member[t - 1, j] or not price > 0 or not a > 0 or cash < price * 1.003:
                    continue
                if planner and rules.exits != "fixed":
                    made = planner(t, j)
                    if not made:
                        continue
                    stop, target, max_days = made
                else:
                    stop, max_days = price - rules.stop_atr * a, rules.max_days
                    target = price + rules.target_r * (price - stop)
                if not 0 < stop < price < target:  # opened beyond the plan
                    continue
                qty = int(min(equity_open * rules.risk_pct / 100 / (price - stop), equity_open * rules.max_pct / 100 / price, cash / (price * 1.003),
                              0.01 * np.nan_to_num(turnover[t - 1, j]) / price))
                if qty < 1:
                    continue
                cost = qty * price + charges(rules.kind, "BUY", "CNC", qty * price)
                cash -= cost
                costs += cost - qty * o[t, j]
                open_[j] = {"qty": qty, "price": price, "cost": cost, "stop": stop, "target": target, "day": t, "max_days": max_days, "dividends": 0.0,
                            "risk": qty * (price - stop), "leave": "", "mark": price, "first": stop, "best": price, "hit": False}
        # 2. the day itself: stop before target. A trailing stop follows in the evening, because a day does not tell which came first
        for j in list(open_):
            x = open_[j]
            if not c[t, j] > 0:  # no price for over a week: merged, suspended or delisted
                close(j, x["mark"] * (1 - slip), t, "Stopped trading")
                continue
            if shut and shut["down"][t, j]:  # no sale on such a day, and that includes the stop loss
                x["mark"] = c[t, j]
                if c[t, j] <= x["stop"]:
                    x["leave"] = "Stop loss"  # it goes at the first price of the next free day
                    waited.add((j, x["day"]))
                elif not x["leave"]:
                    x["leave"] = "Time limit" if t - x["day"] >= x["max_days"] else "Signal turned" if score[t, j] < LEAVE else ""
            elif l[t, j] <= (edge := x["price"] - rules.close_line * (x["price"] - x["first"]) if rules.close_line else x["stop"]):
                close(j, min(edge, o[t, j] if t > x["day"] else edge) * (1 - slip), t, "Emergency line" if rules.close_line else stopped(x))
            elif h[t, j] >= x["target"] and not x["hit"] and not (rules.ride_gap and trailing.early(t - x["day"], x["max_days"]) and c[t, j] > x["target"]):
                close(j, max(x["target"], o[t, j] if t > x["day"] else x["target"]) * (1 - slip), t, "Target")
            else:
                x["mark"], x["best"] = c[t, j], max(x["best"], h[t, j])
                below = stopped(x) if rules.close_line and c[t, j] < x["stop"] else ""
                if x["hit"] or h[t, j] >= x["target"]:  # a day that closes below its target was sold there, as before
                    x["hit"], x["stop"] = True, trailing.ride(1, x["price"], x["first"], x["best"], x["stop"], x["target"], rules.ride_gap, rules.ride_room)
                else:
                    x["stop"] = trailing.follow(1, x["price"], x["first"], x["best"], x["stop"], rules.trail_start, rules.trail_gap)
                if below:
                    x["leave"] = below
                elif t - x["day"] >= x["max_days"]:
                    x["leave"] = "Time limit"
                elif score[t, j] < LEAVE:
                    x["leave"] = "Signal turned"
        held = sum(x["qty"] * x["mark"] for x in open_.values())
        curve[t - start], idle[t - start] = cash + held, cash / (cash + held)
        invested += held / curve[t - start]
    for j in list(open_):
        close(j, open_[j]["mark"] * (1 - slip), n - 1, "End of test")
    curve[-1] = cash

    return {"stats": stats(curve, trades, rules.capital, dates[start:]), "trades": trades, "invested": round(100 * invested / len(curve)), "values": curve, "idle": idle, "costs": costs, "waited": len(waited)}


def hold(p: Panel, choose, every: int, rules: Rules) -> np.ndarray:
    """Account value of an equal-weight portfolio, re-chosen every `every` days at
    the open, with real costs and dividends. `choose(t)` may use days before t."""
    o, c, n = p.open.to_numpy(), p.close.to_numpy(), len(p.close)
    paid = p.dividend.to_numpy() if p.dividend is not None else np.zeros(c.shape)
    slip, start = rules.slippage_bps / 1e4, first_day(n)
    cash, qty, mark, curve = rules.capital, np.zeros(c.shape[1]), np.zeros(c.shape[1]), np.empty(n - start)

    def trade(j, change, price):
        nonlocal cash
        side = "BUY" if change > 0 else "SELL"
        price *= 1 + slip if change > 0 else 1 - slip
        cash -= change * price + charges(rules.kind, side, "CNC", abs(change) * price)
        qty[j] += change

    for t in range(start, n):
        cash += float(qty @ paid[t])
        for j in np.flatnonzero((qty > 0) & ~(c[t] > 0)):
            trade(j, -qty[j], mark[j])
        if (t - start) % every == 0:
            want = {int(j) for j in choose(t) if o[t, j] > 0}
            price = np.where(o[t] > 0, o[t], mark)
            share = (cash + float(qty @ price)) * 0.995 / max(1, len(want))  # leaves room for costs
            change = {j: (share / price[j] if j in want else 0.0) - qty[j] for j in want | set(np.flatnonzero(qty > 0).tolist())}
            # Sell first. Leave holdings that are already within a tenth of their share.
            for j, d in sorted(change.items(), key=lambda x: x[1] * price[x[0]]):
                if j not in want or abs(d) * price[j] > 0.1 * share:
                    trade(j, d, price[j])
        mark = np.where(c[t] > 0, c[t], mark)
        curve[t - start] = cash + float(qty @ mark)
    return curve


def _members(p: Panel):
    ok = (p.close.notna() if p.member is None else p.close.notna() & p.member).to_numpy()
    return lambda t: np.flatnonzero(ok[t - 1])


def strongest(p: Panel, most=20):
    """The plainest known rule: the strongest fifth over a year, skipping the last month."""
    members, past = _members(p), (p.close.shift(21) / p.close.shift(252)).to_numpy()

    def choose(t):
        found = [j for j in members(t) if past[t - 1, j] > 0]
        return sorted(found, key=lambda j: -past[t - 1, j])[:min(most, max(1, len(found) // 5))]
    return choose


def by_year(days, curves: dict[str, np.ndarray], capital: float) -> list[list]:
    """[year, return of each curve in %] for every calendar year touched."""
    f = pd.DataFrame(curves, index=days)
    ends = f.groupby(f.index.year).last()
    moves = ends / ends.shift().fillna(capital) - 1
    return [[int(y), *(round(100 * float(v), 1) for v in row)] for y, row in zip(moves.index, moves.to_numpy())]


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
    return buy_share(sig.bull, sig.bear)


def replay(p: Panel, sig: Signals, rules: Rules, progress=None, fund: pd.Series | None = None) -> dict:
    """One stretch of history: the combined engine, then every strategy alone.
    Working out a live plan for every stock, day and strategy would take an hour, so
    the strategies are compared with each other on the fixed stop and target instead."""
    planner = Planner(p, sig, rules) if rules.exits != "fixed" else None
    vote = combined_conviction(sig)
    main = run(p, vote, rules, planner, progress)
    days = p.close.index[-len(main["values"]):]
    nifty = fund if fund is not None else p.index
    out = {"days": days, "engine": main, "stress": run(p, vote, replace(rules, slippage_bps=2 * rules.slippage_bps), planner, progress),
           "nifty": nifty.reindex(nifty.index.union(days)).ffill().loc[days].to_numpy(), "held": hold(p, _members(p), 63, rules), "simple": hold(p, strongest(p), 21, rules), "alone": {}}
    for i, s in enumerate(LIBRARY):
        # One strategy alone: a score of +0.4 or better counts as a buy.
        out["alone"][s.key] = run(p, 0.5 + sig.scores[s.key] / 2, replace(rules, exits="fixed"))
        if progress:
            progress(i + 1, len(LIBRARY))
    return out


def after_tax(days: pd.DatetimeIndex, values: np.ndarray, gains: list[tuple[str, float, int]], idle: np.ndarray | None = None) -> np.ndarray:
    """The account when each financial year's tax is paid out of it on 31 March. `gains`
    holds (day sold, profit, days held) in rupees of the untaxed account. With `idle`, the
    share of the account in cash each day also earns what a liquid fund leaves after tax."""
    year = np.where(days.month >= 4, days.year, days.year - 1)
    sold: dict[int, list[float]] = {}
    for day, profit, held in gains:
        d = pd.Timestamp(day)
        sold.setdefault(d.year if d.month >= 4 else d.year - 1, [0.0, 0.0])[held > 250] += profit
    left, owed = np.ones(len(days)), (0.0, 0.0)
    for y in np.unique(year):
        last = int(np.flatnonzero(year == y)[-1])
        tax, owed = income_tax(*sold.get(int(y), (0.0, 0.0)), owed)
        left[last:] *= max(0.0, 1 - tax / values[last])
    earned = 1.0 if idle is None else np.cumprod(1 + idle * CASH_RATE * (1 - CASH_TAX) / 248)
    return values * left * earned


def _chain(curves: list[np.ndarray], capital: float) -> np.ndarray:
    """Join stretches that each began with the same capital into one account."""
    out, now = [], 1.0
    for x in curves:
        out.append(x * now)
        now *= x[-1] / capital
    return np.concatenate(out)


def report(parts: list[dict], rules: Rules, index_fund: bool = False) -> dict:
    """The results of one or more stretches, joined end to end."""
    cap, days = rules.capital, parts[0]["days"].append([x["days"] for x in parts[1:]])
    join = lambda get: _chain([get(x) for x in parts], cap)  # noqa: E731
    traded = lambda get: [t for x in parts for t in get(x)["trades"]]  # noqa: E731
    values, held, simple = join(lambda x: x["engine"]["values"]), join(lambda x: x["held"]), join(lambda x: x["simple"])
    nifty = np.concatenate([x["nifty"] for x in parts])
    nifty = nifty / nifty[0] * cap
    trades = traded(lambda x: x["engine"])
    main = {"stats": stats(values, trades, cap, days), "stress_stats": stats(join(lambda x: x["stress"]["values"]), traded(lambda x: x["stress"]), cap, days),
            "index_stats": stats(nifty, [], cap, days), "basket_stats": stats(held, [], cap, days), "momentum_stats": stats(simple, [], cap, days), "index_fund": index_fund,
            "invested": round(sum(x["engine"]["invested"] * len(x["days"]) for x in parts) / len(days)),
            "years": by_year(days, {"engine": values, "held": held, "momentum": simple, "nifty": nifty}, cap)}
    scale = np.cumprod([1.0, *(x["engine"]["values"][-1] / cap for x in parts[:-1])])  # each stretch began with the same capital again
    gains = [(t["closed"], t["pnl"] * k, t["days"]) for x, k in zip(parts, scale) for t in x["engine"]["trades"]]
    idle = np.concatenate([x["engine"]["idle"] for x in parts])
    held_for = len(days)  # the fund is bought once and sold on the last day
    grown = lambda v: round(100 * float((max(v[-1], 1) / cap) ** (1 / main["stats"]["years"]) - 1), 1)  # noqa: E731
    main["after_tax"] = {"engine": grown(after_tax(days, values, gains)), "with_cash": grown(after_tax(days, values, gains, idle)),
                         "index": grown(after_tax(days, nifty, [(days[-1].date().isoformat(), nifty[-1] - cap, held_for)]))}
    main["cost_pct"] = round(sum(100 * x["engine"]["costs"] / float(np.mean(x["engine"]["values"])) for x in parts) / main["stats"]["years"], 1)
    every = max(1, len(days) // 1500)  # a long test does not need every day drawn
    pick = sorted({*range(0, len(days), every), len(days) - 1})
    main["curve"] = [[days[i].date().isoformat(), round(float(values[i])), round(float(nifty[i])), round(float(held[i]))] for i in pick]
    results = {s.key: stats(join(lambda x, k=s.key: x["alone"][k]["values"]), traded(lambda x, k=s.key: x["alone"][k]), cap, days) for s in LIBRARY}
    spread = float(np.std([x["sharpe"] / math.sqrt(252) for x in results.values()]))
    main["lab"] = sorted(({"key": k, "label": BY_KEY[k].label, "family": BY_KEY[k].family, "confidence": round(100 * confidence(x.pop("_r"), TRIES, spread)), **x}
                          for k, x in results.items()), key=lambda r: -r["sharpe"])
    main["stats"]["confidence"] = round(100 * confidence(main["stats"].pop("_r"), TRIES, spread))
    main["tries"] = TRIES
    main["waited"] = sum(x["engine"]["waited"] for x in parts)
    for k in ("index_stats", "basket_stats", "momentum_stats", "stress_stats"):
        main[k].pop("_r")
    main["trades"] = trades[::-1][:200]
    return main


def lab(p: Panel, sig: Signals, rules: Rules, progress=None, fund: pd.Series | None = None) -> dict:
    """`fund` is the price of a NIFTY 50 fund that reinvests dividends."""
    return report([replay(p, sig, rules, progress, fund)], rules, fund is not None)

"""Entry, stop, target, holding time and size for one stock, bought or sold short.

Candidate stops and targets come from support and resistance. Each pair is then
played out over simulated futures built from the stock's own recent days, and
the pair with the best average outcome after costs wins.
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .ensemble import HORIZON

PATHS = 1200  # simulated futures in a backtest, which needs thousands of plans. Live plans use the "futures" setting
MAX_RR = 3.0  # far targets look good on paper and almost never fill


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    days: int  # longest holding time in trading days
    min_stop: float  # stop distance limits, in ATRs
    max_stop: float
    min_rr: float
    span: str


STYLES = {s.key: s for s in (
    Style("intraday", "Intraday", 1, 0.35, 0.9, 1.1, "same day, out by 3:15 pm"),
    Style("short", "Short swing", 10, 1.0, 2.2, 1.3, "2 days to 2 weeks"),
    Style("swing", "Swing", 30, 1.3, 3.2, 1.4, "1 to 6 weeks"),
    Style("positional", "Positional", 120, 3.0, 7.0, 1.5, "2 to 6 months, review for longer"),
)}
# Exact holding periods, in trading days. Stops widen with time, in step with the four above.
PERIODS = {s.key: s for s in (
    Style("1D", "1 day", 1, 0.35, 0.9, 1.1, "sell by the next trading day"),
    Style("4D", "4 days", 4, 0.7, 1.6, 1.2, "up to 4 trading days"),
    Style("1W", "1 week", 5, 0.8, 1.8, 1.25, "up to 1 week"),
    Style("2W", "2 weeks", 10, 1.0, 2.2, 1.3, "up to 2 weeks"),
    Style("1M", "1 month", 21, 1.2, 2.9, 1.35, "up to 1 month"),
    Style("3M", "3 months", 63, 2.2, 5.0, 1.45, "up to 3 months"),
    Style("6M", "6 months", 126, 3.0, 7.0, 1.5, "up to 6 months"),
    Style("9M", "9 months", 189, 3.6, 8.5, 1.5, "up to 9 months"),
    Style("1Y", "1 year", 252, 4.0, 10.0, 1.5, "up to 1 year"),
    Style("5Y", "5 years", 1260, 7.0, 18.0, 1.5, "up to 5 years"),
)}
EVERY = {**STYLES, **PERIODS}
# The exact periods that fit inside each of the four styles.
FAMILY = {"intraday": ("1D",), "short": ("4D", "1W", "2W"), "swing": ("2W", "1M", "3M"), "positional": ("3M", "6M", "9M", "1Y", "5Y")}
FADE = 120  # days a buy signal may lift the average. After that no edge is claimed
MARKET = math.log(1.10) / 248  # what every share is taken to earn a day: 10% a year. Too high in a bad decade
CALM = 15.0  # days for most of today's unusual calm or unrest to pass
CELLS = 3_000_000  # path-days simulated at once, so five-year plans fit in memory


def tick(price: float, down=True, size: float | None = None) -> float:
    size = size or (0.01 if price < 250 else 0.05 if price < 1000 else 0.1 if price < 5000 else 0.5 if price < 10000 else 1.0)
    steps = price / size
    return round((math.floor(steps + 1e-9) if down else math.ceil(steps - 1e-9)) * size, 2)


def atr_last(f: pd.DataFrame, n=14) -> float:
    prev = f["close"].shift()
    tr = np.maximum(f["high"] - f["low"], np.maximum((f["high"] - prev).abs(), (f["low"] - prev).abs()))
    return float(tr.ewm(alpha=1 / n, adjust=False).mean().iloc[-1])


def levels(f: pd.DataFrame, price: float) -> dict:
    """Prices where the stock has turned or traded heavily, merged into zones."""
    f = f.iloc[-260:]
    unit = max(atr_last(f), price * 0.002)
    hi, lo, n, k = f["high"].to_numpy(), f["low"].to_numpy(), len(f), 4
    points = []
    if n > 2 * k:
        windows = np.lib.stride_tricks.sliding_window_view
        for x, top, source in ((hi, windows(hi, 2 * k + 1).max(1), "swing high"), (lo, windows(lo, 2 * k + 1).min(1), "swing low")):
            for i in (np.flatnonzero(x[k:n - k] == top) + k).tolist():
                points.append((x[i], 0.4 + 0.6 * i / n, source))  # recent turns matter more
    recent = f.iloc[-120:]
    if recent["volume"].sum() > 0 and recent["high"].max() > recent["low"].min():
        mid = ((recent["high"] + recent["low"] + recent["close"]) / 3).to_numpy()
        hist, edges = np.histogram(mid, bins=30, weights=recent["volume"].to_numpy())
        for j in range(1, 29):
            if hist[j] > 1.5 * hist.mean() and hist[j] >= hist[j - 1] and hist[j] >= hist[j + 1]:
                points.append(((edges[j] + edges[j + 1]) / 2, 0.8, "heavy volume"))
    points += [(float(hi.max()), 1.0, "52-week high" if n > 200 else "period high"),
               (float(lo.min()), 1.0, "52-week low" if n > 200 else "period low")]
    zones: list[dict] = []
    for value, weight, source in sorted(points):
        z = zones[-1] if zones else None
        if z and value - z["price"] < 0.6 * unit:
            total = z["strength"] + weight
            z["price"] = (z["price"] * z["strength"] + value * weight) / total
            z["strength"], z["touches"] = total, z["touches"] + 1
            z["sources"].add(source)
        else:
            zones.append({"price": float(value), "strength": weight, "touches": 1, "sources": {source}})
    for z in zones:
        z["price"], z["strength"], z["sources"] = round(z["price"], 2), round(z["strength"], 2), sorted(z["sources"])
    below = sorted((z for z in zones if z["price"] < price - 0.15 * unit), key=lambda z: -z["price"])
    above = sorted((z for z in zones if z["price"] > price + 0.15 * unit), key=lambda z: z["price"])
    return {"support": below[:6], "resistance": above[:6], "atr": unit}


def _futures(f: pd.DataFrame, days: int, drift: float, seed: int, paths: int = PATHS):
    """Simulated paths: real days replayed in random 5-day blocks, so gaps, wide
    ranges and quiet spells keep their true shape. They start as jumpy as the share is
    today and drift back to its usual. On average a path earns the market's growth plus
    `drift`, and nothing more, however jumpy the share is."""
    paths = min(paths, CELLS // days)
    f = f.iloc[-max(300, 2 * days):]
    prev = f["close"].shift()
    r = np.log(pd.DataFrame({k: f[k] / prev for k in ("open", "high", "low", "close")})).dropna().clip(-0.25, 0.25).to_numpy()
    if len(r) < 20:
        return None
    close = r[:, 3]
    now = math.sqrt(pd.Series(close ** 2).ewm(span=30).mean().iloc[-1])
    day = np.arange(1, days + 1)
    scale = float(np.clip(now / (close.std() or 1), 0.4, 2.5)) ** (0.3 + 0.7 * np.exp(-day / CALM))
    r = r - close.mean()
    # Ups and downs of the same size in logs average to a gain in rupees. That gain is
    # an accident of the arithmetic, larger for jumpier shares, so it is taken off.
    free = np.log(np.exp(r[:, 3][:, None] * scale).mean(axis=0))
    rng = np.random.default_rng(seed)
    start = rng.integers(0, len(r), size=(paths, math.ceil(days / 5)))  # every past day is equally likely
    pick = (start[:, :, None] + np.arange(5)).reshape(paths, -1)[:, :days] % len(r)
    step = MARKET + np.where(day <= FADE, drift, 0.0) - free
    end = np.cumsum(r[pick, 3] * scale + step, axis=1)
    begin = np.hstack([np.zeros((paths, 1)), end[:, :-1]]) + step
    return {"open": np.exp(begin + r[pick, 0] * scale), "high": np.exp(begin + r[pick, 1] * scale), "low": np.exp(begin + r[pick, 2] * scale), "close": np.exp(end)}


def _same_day(f: pd.DataFrame, drift: float, seed: int, paths: int = PATHS):
    """Like _futures, for a trade opened and closed on one day: real days from open to
    close. The jump overnight is left out, because such a trade never sleeps on it."""
    f = f.iloc[-300:]
    r = np.log(pd.DataFrame({k: f[k] / f["open"] for k in ("high", "low", "close")})).replace([np.inf, -np.inf], np.nan).dropna().clip(-0.2, 0.2).to_numpy()
    if len(r) < 20:
        return None
    close = r[:, 2]
    now = math.sqrt(pd.Series(close ** 2).ewm(span=30).mean().iloc[-1])
    r = (r - close.mean()) * float(np.clip(now / (close.std() or 1), 0.4, 2.5))
    day = np.exp(r + drift - math.log(np.exp(r[:, 2]).mean()))[np.random.default_rng(seed).integers(0, len(r), paths)]
    return {"open": np.ones((paths, 1)), "high": day[:, :1], "low": day[:, 1:2], "close": day[:, 2:]}


def _first(hit: np.ndarray, days: int) -> np.ndarray:
    """The first day each path touched a level, or days + 1 if it never did."""
    at = hit.argmax(1)
    return np.where(hit[np.arange(len(hit)), at], at, days + 1)


def _outcome(sim: dict, stop: float, target: float, day_s: np.ndarray, day_t: np.ndarray, cost: float, days: int) -> dict:
    """stop and target are ratios to entry. If one day touches both, assume the stop."""
    win, loss = day_t < day_s, (day_s <= day_t) & (day_s <= days)
    row = np.arange(len(day_s))
    gap = np.minimum(stop, sim["open"][row, np.minimum(day_s, days - 1)])  # a gap down fills worse than the stop
    result = np.where(win, target, np.where(loss, gap, sim["close"][:, -1])) - 1 - cost
    return _summary(result, win, loss, np.minimum(np.minimum(day_t, day_s) + 1, days))


def _summary(result: np.ndarray, win: np.ndarray, loss: np.ndarray, held: np.ndarray) -> dict:
    # Average result for its spread, put on a yearly footing so that periods compare fairly.
    pace = result.mean() / (result.std() or 1) * math.sqrt(252 / held.mean())
    return {"p_target": float(win.mean()), "p_stop": float(loss.mean()), "ev": float(result.mean()), "pace": float(pace), "p_gain": float((result > 0).mean()),
            "days": int(np.median(held[win])) if win.sum() > 20 else int(np.median(held)),
            "low_days": int(np.percentile(held[win] if win.sum() > 20 else held, 20)),
            "high_days": int(np.percentile(held[win] if win.sum() > 20 else held, 80))}


def _drift(edge: float) -> float:
    # Half the measured edge: past averages always flatter the future.
    return float(np.clip(0.5 * edge / HORIZON, -0.0015, 0.0015))


def make(f: pd.DataFrame, symbol: str, price: float, style_key: str, edge: float, cost: float, zones: dict | None = None, paths: int = PATHS,
         sim: dict | None = None) -> dict | None:
    """`edge` is how far shares with this score beat the average share over HORIZON days
    (Calibration.lead). `sim` may hold ready-made futures at least as long as the style."""
    style = EVERY[style_key]
    if len(f) < 25 or price <= 0:
        return None
    zones = zones or levels(f, price)
    unit = zones["atr"]
    seed = zlib.crc32(symbol.encode())
    sim = _same_day(f, _drift(edge), seed, paths) if style_key == "intraday" else sim or _futures(f, style.days, _drift(edge), seed, paths)
    if sim is None:
        return None
    sim = {k: v[:, :style.days] for k, v in sim.items()}
    stops = [(price - m * unit, "volatility") for m in np.linspace(style.min_stop, style.max_stop, 4)]
    stops += [(z["price"] - 0.25 * unit, "below support") for z in zones["support"]
              if style.min_stop * unit <= price - (z["price"] - 0.25 * unit) <= style.max_stop * unit]
    reach = 1.2 * unit * math.sqrt(style.days)
    targets = [(z["price"] - 0.1 * unit, "at resistance") for z in zones["resistance"] if 0.4 * unit < z["price"] - 0.1 * unit - price <= reach]
    targets += [(price + m * unit * math.sqrt(style.days), "volatility") for m in (0.45, 0.65, 0.9, 1.2)]
    best, reached = None, {t: None for t, _ in targets}
    for stop, stop_why in stops:
        if stop <= 0:
            continue
        risk, day_s = price - stop, None
        for target, target_why in targets:
            rr = (target - price) / risk
            if not style.min_rr <= rr <= MAX_RR:
                continue
            if day_s is None:
                day_s = _first(sim["low"] <= stop / price, style.days)
            if reached[target] is None:
                reached[target] = _first(sim["high"] >= target / price, style.days)
            o = _outcome(sim, stop / price, target / price, day_s, reached[target], cost, style.days)
            # Average outcome per rupee risked, preferring targets that are reached
            # reasonably often and levels the market has respected before.
            merit = o["ev"] / (risk / price) + 0.6 * min(o["p_target"], 0.45) + 0.05 * (stop_why == "below support") + 0.05 * (target_why == "at resistance")
            if best is None or merit > best["merit"]:
                best = {"merit": merit, "stop": stop, "target": target, "stop_why": stop_why, "target_why": target_why, "rr": rr, **o}
    if best is None:
        return None
    return _finish(style, price, tick(best["stop"]), tick(best["target"]), best, len(sim["close"]), min(len(f) - 1, max(300, 2 * style.days)))


def _finish(style: Style, price: float, stop: float, target: float, best: dict, paths: int, past: int) -> dict:
    risk, gain = abs(price - stop), abs(target - price)
    return {"style": style.key, "label": style.label, "span": style.span, "entry": round(price, 2), "stop": stop, "target": target,
            "stop_why": best["stop_why"], "target_why": best["target_why"], "rr": round(gain / risk, 2) if risk else 0.0,
            "p_target": round(best["p_target"], 3), "p_stop": round(best["p_stop"], 3), "ev_pct": round(100 * best["ev"], 2), "pace": round(best["pace"], 2),
            "days": best["days"], "low_days": best["low_days"], "high_days": best["high_days"], "max_days": style.days,
            "risk_pct": round(100 * risk / price, 2), "gain_pct": round(100 * gain / price, 2),
            "sim": f"{paths:,} simulated futures from this stock's last {past:,} days"}


def make_all(f: pd.DataFrame, symbol: str, price: float, edge: float, cost: float, zones: dict | None = None, paths: int = PATHS, keys=tuple(EVERY),
             day_cost: float | None = None) -> dict[str, dict]:
    """The plan for several holding times at once. They share one set of futures,
    so differences between them come from the holding time and not from luck."""
    if len(f) < 25 or price <= 0:
        return {}
    zones, seed, out, groups = zones or levels(f, price), zlib.crc32(symbol.encode()), {}, {}
    if "intraday" in keys and (made := make(f, symbol, price, "intraday", edge, cost if day_cost is None else day_cost, zones, paths)):
        out["intraday"] = made
    for k in [k for k in keys if k != "intraday"]:  # a year of futures covers every shorter period. Five years needs its own
        groups.setdefault(EVERY[k].days <= 252, []).append(k)
    for found in groups.values():
        sim = _futures(f, max(EVERY[k].days for k in found), _drift(edge), seed, paths)
        for k in found if sim else ():
            made = make(f, symbol, price, k, edge, cost, zones, paths, sim)
            if made:
                out[k] = made
    return {k: out[k] for k in keys if k in out}


def check(f: pd.DataFrame, symbol: str, price: float, stop: float | None, target: float | None, days: int, edge: float, paths: int = PATHS) -> dict | None:
    """What the rest of a planned hold looks like from today's price: which exit is
    likely to come first within `days`, and whether waiting beats selling now. Costs
    are left out, because the sale costs the same either way."""
    days = max(1, int(days))
    sim = _futures(f, days, _drift(edge), zlib.crc32(symbol.encode()), paths) if len(f) >= 25 and price > 0 else None
    if sim is None:
        return None
    low, high = (stop or 0.0) / price, target / price if target else math.inf
    o = _outcome(sim, low, high, _first(sim["low"] <= low, days), _first(sim["high"] >= high, days), 0.0, days)
    return {"p_target": round(o["p_target"], 3), "p_stop": round(o["p_stop"], 3), "p_gain": round(o["p_gain"], 3), "ev_pct": round(100 * o["ev"], 2),
            "pace": round(o["pace"], 2), "days": days, "paths": len(sim["close"])}


def best_period(plans: dict[str, dict], style_key: str, usual: str | None = None) -> str | None:
    """The section's usual period if it has one, or else the exact period, within the
    recommended style, that pays most for its risk and time. Five years is left for the
    owner to pick: no history is long enough to check it."""
    if usual in plans:
        return usual
    fits = [k for k in FAMILY[style_key] if k in plans and k != "5Y"]
    return max(fits, key=lambda k: plans[k]["pace"], default=None)


def make_short(f: pd.DataFrame, symbol: str, price: float, edge: float, cost: float, zones: dict | None = None, paths: int = PATHS) -> dict | None:
    """Sell first and buy back the same day, which is the only short sale NSE's cash
    market allows. Each future is one real day from open to close. `edge` is the
    average open-to-close move measured after days like this one."""
    zones, style = zones or levels(f, price), STYLES["intraday"]
    recent = f.iloc[-300:]
    r = np.log(pd.DataFrame({k: recent[k] / recent["open"] for k in ("high", "low", "close")})).replace([np.inf, -np.inf], np.nan).dropna().clip(-0.2, 0.2).to_numpy()
    if len(r) < 20 or price <= 0:
        return None
    unit, close = zones["atr"], r[:, 2]
    now = math.sqrt(pd.Series(close ** 2).ewm(span=30).mean().iloc[-1])
    scale = float(np.clip(now / (close.std() or 1), 0.4, 2.5))
    r = (r - close.mean()) * scale
    shift = float(np.clip(0.5 * edge, -0.004, 0.004)) - math.log(np.exp(r[:, 2]).mean())
    day = np.exp(r + shift)[np.random.default_rng(zlib.crc32(symbol.encode())).integers(0, len(r), paths)]
    high, low, end = day[:, 0], day[:, 1], day[:, 2]
    stops = [(price + m * unit, "volatility") for m in np.linspace(style.min_stop, style.max_stop, 4)]
    stops += [(z["price"] + 0.1 * unit, "above resistance") for z in zones["resistance"]
              if style.min_stop * unit <= z["price"] + 0.1 * unit - price <= style.max_stop * unit]
    targets = [(price - m * unit, "volatility") for m in (0.45, 0.65, 0.9, 1.2)]
    targets += [(z["price"] + 0.1 * unit, "at support") for z in zones["support"] if 0.4 * unit < price - z["price"] - 0.1 * unit <= 1.2 * unit]
    best = None
    for stop, stop_why in stops:
        for target, target_why in targets:
            rr = (price - target) / (stop - price)
            if target <= 0 or not style.min_rr <= rr <= MAX_RR:
                continue
            loss = high >= stop / price  # if one day touches both, assume the stop
            win = ~loss & (low <= target / price)
            o = _summary(1 - np.where(loss, stop / price, np.where(win, target / price, end)) - cost, win, loss, np.ones(paths))
            merit = o["ev"] / (stop / price - 1) + 0.6 * min(o["p_target"], 0.45) + 0.05 * (stop_why == "above resistance") + 0.05 * (target_why == "at support")
            merit -= 5 * max(0, 0.15 - o["p_target"])  # a target almost never reached in one day is no plan
            if best is None or merit > best["merit"]:
                best = {"merit": merit, "stop": stop, "target": target, "stop_why": stop_why, "target_why": target_why, **o}
    if best is None:
        return None
    made = _finish(style, price, tick(best["stop"], down=False), tick(best["target"], down=False), best, paths, len(r))
    return made | {"side": "SELL", "label": "Short sale", "span": "same day only, bought back by 3:15 pm"}


def choose_style(verdict: str, atr_pct: float, turnover: float, series: str) -> tuple[str, str]:
    """Holds of months keep far more after costs than holds of weeks (diary, test 3),
    so only weak or unknown companies get short trades, and weak ones only when they
    trade enough to get out of."""
    crore = turnover / 1e7
    if verdict == "Strong":
        return "positional", "Strong company: suited to holding for months, up to a year"
    if verdict == "Weak":
        if crore < 2:
            return "short", "Weak company with thin trading: hard to exit, best avoided"
        if atr_pct >= 3.5 and crore >= 25 and series == "EQ":
            return "intraday", "Weak company, but busy and fast-moving: day trade, or swing under a week"
        return "short", "Weak company: keep it to days or a couple of weeks"
    if verdict == "Unknown":
        return "short", "No reliable accounts: keep trades short and small"
    return "positional", "Average company: held for months, because costs eat most of what shorter trades make"


def size(price: float, stop: float, capital: float, cash: float, risk_pct: float, max_pct: float, daily_turnover: float, side: str = "BUY") -> dict:
    """Shares to trade so that hitting the stop costs only the chosen slice of capital."""
    if side == "SELL" and stop > price > 0:
        return _size(price, stop - price, capital, cash, risk_pct, max_pct, daily_turnover)
    if price <= stop or price <= 0 or side == "SELL":
        return {"qty": 0, "limit": "stop"}
    return _size(price, price - stop, capital, cash, risk_pct, max_pct, daily_turnover)


def _size(price: float, risk: float, capital: float, cash: float, risk_pct: float, max_pct: float, daily_turnover: float) -> dict:
    limits = {
        "risk per trade": capital * risk_pct / 100 / risk,
        "maximum position": capital * max_pct / 100 / price,
        "available cash": cash / (price * 1.003),
        "market liquidity": 0.01 * daily_turnover / price if daily_turnover else math.inf,
    }
    limit = min(limits, key=limits.get)
    qty = max(0, int(limits[limit]))
    return {"qty": qty, "limit": limit, "value": round(qty * price, 2), "at_risk": round(qty * risk, 2)}


def manage(f: pd.DataFrame, price: float, avg: float, qty: float, stop: float | None, target: float | None, zones: dict,
           weight_pct: float, max_pct: float, line: float | None = None) -> dict:
    """What a position you already hold is asking for, beyond the market signals. `line`: its stop
    counts only at the closing price, and this emergency line at once."""
    unit = zones["atr"]
    trail = float(f["high"].iloc[-22:].max() - 3 * unit)  # chandelier exit
    risk = max(avg - stop, 0.5 * unit) if stop and stop < avg else 2.5 * unit
    gain_r = (price - avg) / risk
    d = f["close"].diff()
    up, down = d.clip(lower=0).ewm(alpha=1 / 14).mean().iloc[-1], (-d.clip(upper=0)).ewm(alpha=1 / 14).mean().iloc[-1]
    rsi = 100 * up / (up + down) if up + down else 50
    stretched = rsi > 72
    near = any(0 <= z["price"] - price < 0.4 * unit for z in zones["resistance"])
    notes, sell, hold, part = [], 0.0, 0.0, 0.0
    if line and line < price <= stop:
        sell = 0.1
        notes.append("Below your stop loss, which counts only at the closing price")
    elif stop and price <= stop:
        sell, part = 0.8, 1.0
        notes.append("Price is at or below your stop loss")
    elif price < trail and gain_r < 0:
        sell, part = 0.35, 1.0
        notes.append("Losing, and below its trailing stop")
    elif price < trail:
        sell, part = 0.25, 0.5
        notes.append("Fell below its trailing stop, so protect the remaining profit")
    elif target and price >= target:
        sell, part = 0.3, 0.5
        notes.append("Target reached: bank half and trail the rest")
    elif gain_r >= 2 and (stretched or near):
        sell, part = 0.2, 0.5
        notes.append(f"Up {gain_r:.1f} times your risk and " + ("overbought" if stretched else "at resistance"))
    elif gain_r >= 1 and (stretched or near):
        sell, part = 0.12, 1 / 3
        notes.append(f"Up {gain_r:.1f} times your risk: a partial sale locks some in")
    else:
        hold = 0.15
        notes.append("Above its trailing stop, trend still intact")
    if weight_pct > max_pct:
        part = max(part, 1 - max_pct / weight_pct)
        sell += 0.08
        notes.append(f"{weight_pct:.0f}% of your account is in this one stock, over your {max_pct:.0f}% limit")
    units = int(round(qty * part)) if qty >= 2 else int(qty) if part >= 1 else 0
    safer = max(trail, avg) if gain_r >= 1 else trail
    return {"extra_sell": sell, "extra_hold": hold, "sell_part": round(part, 2), "sell_qty": min(units, int(qty)), "notes": notes,
            "trail_stop": tick(min(safer, price - 0.5 * unit)), "gain_r": round(gain_r, 2), "gain_pct": round(100 * (price / avg - 1), 2) if avg else 0,
            "rsi": round(float(rsi), 1)}

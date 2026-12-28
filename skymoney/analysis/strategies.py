"""The strategy library.

Each strategy turns the price panel into a date x symbol table of scores between
-1 (strong sell) and +1 (strong buy). A score on day t uses data up to day t
only; tests/test_strategies.py proves that by cutting off the future and checking
nothing changes. NaN means "not enough history, abstain".

What this is and is not: trading firms do not publish their models, and their
speed (colocation, microseconds) cannot be copied from a PC. What carries over
to trades lasting days or weeks is the published mathematics below.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from ..data.prices import Panel

DF = pd.DataFrame


# ---------- building blocks ----------

def ema(x, n):
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(x, n):
    return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def true_range(p: Panel) -> DF:
    prev = p.close.shift()
    return np.maximum(p.high - p.low, np.maximum((p.high - prev).abs(), (p.low - prev).abs()))


def atr(p: Panel, n=14) -> DF:
    return wilder(true_range(p), n)


def rsi(c: DF, n: int) -> DF:
    d = c.diff()
    up, down = wilder(d.clip(lower=0), n), wilder(-d.clip(upper=0), n)
    return 100 * up / (up + down).replace(0, np.nan)


def adx(p: Panel, n=14):
    up, down = p.high.diff(), -p.low.diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    tr = wilder(true_range(p), n).replace(0, np.nan)
    pdi, mdi = 100 * wilder(plus, n) / tr, 100 * wilder(minus, n) / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return wilder(dx, n), pdi, mdi


def busy_volume(p: Panel) -> DF:
    """Volume against what is usual for that time of day. Daily candles have no time of day."""
    return p.volume if p.busy is None else p.volume.div(p.busy, axis=0)


def zscore(x: DF, n: int) -> DF:
    return (x - x.rolling(n).mean()) / x.rolling(n).std().replace(0, np.nan)


def rank_score(x: DF, p: Panel, least=8) -> DF:
    """Cross-sectional rank mapped to [-1, 1]. Needs enough peers to mean anything.
    Only stocks in the group on that day count as peers."""
    if p.member is not None:
        x = x.where(p.member)
    count = x.notna().sum(axis=1)
    r = x.rank(axis=1, pct=True).sub(0.5 / count.replace(0, np.nan), axis=0)
    return (2 * r - 1).where(count >= least)


def squash(x: DF) -> DF:
    return np.tanh(x)


def variance_ratio(c: DF, k=5, n=120) -> DF:
    """Lo and MacKinlay: above 1 the stock trends, below 1 it snaps back."""
    r = np.log(c).diff()
    return r.rolling(k).sum().rolling(n).var() / (k * r.rolling(n).var()).replace(0, np.nan)


def trendiness(p: Panel) -> DF:
    """0 = choppy, 1 = trending. Splits weight between trend and reversion models."""
    a, _, _ = adx(p)
    vr = variance_ratio(p.close)
    return (0.5 * ((a - 15) / 20).clip(0, 1) + 0.5 * ((vr - 0.7) / 0.6).clip(0, 1).fillna(0.5)).fillna(0.5)


# ---------- trend and momentum ----------

def ema_trend(p):
    c, a = p.close, atr(p).replace(0, np.nan)
    strength, _, _ = adx(p)
    raw = 0.5 * squash((ema(c, 20) - ema(c, 50)) / a) + 0.5 * squash((c - ema(c, 200)) / (4 * a))
    return raw * (0.4 + 0.6 * ((strength - 10) / 20).clip(0, 1))


def ts_momentum(p):
    r = np.log(p.close)
    vol = r.diff().ewm(span=60, min_periods=40).std().replace(0, np.nan)
    parts = [squash(r.diff(n) / (vol * np.sqrt(n))) for n in (21, 63, 126, 252)]
    return sum(parts) / 4


def xs_momentum(p):
    r = np.log(p.close)
    vol = r.diff().rolling(126).std().replace(0, np.nan)
    return rank_score((r.shift(21) - r.shift(252)) / vol, p)


def high_52w(p):
    return rank_score(p.close / p.high.rolling(252, min_periods=200).max(), p)


def donchian(p):
    hi, lo = p.high.rolling(55).max(), p.low.rolling(55).min()
    pos = 2 * (p.close - lo) / (hi - lo).replace(0, np.nan) - 1
    volume = busy_volume(p)
    busy = (volume / volume.rolling(50).mean().replace(0, np.nan)).clip(0.5, 1.5).fillna(1)
    return (pos ** 3 * busy).clip(-1, 1)


def macd(p):
    line = ema(p.close, 12) - ema(p.close, 26)
    hist = line - line.ewm(span=9, adjust=False, min_periods=9).mean()
    return squash(3 * hist / atr(p).replace(0, np.nan))


def supertrend(p, n=10, mult=3.0):
    mid, band = (p.high + p.low) / 2, mult * atr(p, n)
    up, dn, c = (mid + band).to_numpy(), (mid - band).to_numpy(), p.close.to_numpy()
    out = np.full(c.shape, np.nan)
    fu, fl, side = up[0].copy(), dn[0].copy(), np.zeros(c.shape[1])
    for t in range(1, len(c)):
        fu = np.where(np.isnan(fu) | (up[t] < fu) | (c[t - 1] > fu), up[t], fu)
        fl = np.where(np.isnan(fl) | (dn[t] > fl) | (c[t - 1] < fl), dn[t], fl)
        ok = ~np.isnan(fu) & ~np.isnan(c[t])
        side = np.where(ok & (c[t] > fu), 1, np.where(ok & (c[t] < fl), -1, side))
        out[t] = np.where(ok & (side != 0), side * 0.7, np.nan)
    return DF(out, p.close.index, p.close.columns)


def ichimoku(p):
    def mid(n):
        return (p.high.rolling(n).max() + p.low.rolling(n).min()) / 2
    tenkan, kijun = mid(9), mid(26)
    a, b = ((tenkan + kijun) / 2).shift(26), mid(52).shift(26)
    top, bottom, unit = np.maximum(a, b), np.minimum(a, b), atr(p).replace(0, np.nan)
    cloud = squash((p.close - top) / unit).where(p.close > top, squash((p.close - bottom) / unit).where(p.close < bottom, 0.0))
    return (0.6 * cloud + 0.4 * squash((tenkan - kijun) / unit)).where(b.notna())


def kalman(p):
    """Local linear trend filter: how fast the hidden price level is moving,
    measured in units of the filter's own uncertainty."""
    y = np.log(p.close).to_numpy()
    n = y.shape[1]
    # How noisy the share is now, not how noisy it was when its history began.
    noise = np.log(p.close).diff().rolling(60, min_periods=20).var().clip(lower=1e-6).ffill().fillna(4e-4).to_numpy()
    q_l, q_s = 0.5, 0.0008  # relative to observation noise
    level, slope, seen = np.zeros(n), np.zeros(n), np.zeros(n)
    p11, p12, p22 = np.full(n, 10.0), np.zeros(n), np.full(n, 0.1)
    out = np.full(y.shape, np.nan)
    for t in range(len(y)):
        ok = ~np.isnan(y[t])
        first = ok & (seen == 0)
        level = np.where(first, y[t], level)
        lp = level + slope
        a11, a12, a22 = p11 + 2 * p12 + p22 + q_l, p12 + p22, p22 + q_s
        k1, k2 = a11 / (a11 + 1), a12 / (a11 + 1)
        err = np.where(ok, y[t] - lp, 0)
        level, slope = np.where(ok, lp + k1 * err, level), np.where(ok, slope + k2 * err, slope)
        p11, p12, p22 = np.where(ok, (1 - k1) * a11, p11), np.where(ok, (1 - k1) * a12, p12), np.where(ok, a22 - k2 * a12, p22)
        seen += ok
        out[t] = np.where(ok & (seen > 60), np.tanh(slope / np.sqrt(noise[t] * p22) / 1.5), np.nan)
    return DF(out, p.close.index, p.close.columns)


def squeeze(p):
    """Bollinger bands inside Keltner channels, then released: trade the release."""
    c, a = p.close, atr(p, 20)
    tight = (2 * c.rolling(20).std() < 1.5 * a)
    recent = tight.astype(float).shift().rolling(6).max() > 0
    mid = (p.high.rolling(20).max() + p.low.rolling(20).min()) / 2
    push = squash((c - (mid + c.rolling(20).mean()) / 2) / a.replace(0, np.nan))
    return push.where(recent & ~tight, 0.0).where(a.notna())


# ---------- mean reversion and statistical arbitrage ----------

LUCK = -2.6  # Dickey and Fuller's 10% limit for 60 values


def rsi2(p):
    c, r = p.close, rsi(p.close, 2)
    up = c > c.rolling(200).mean()
    buy = ((25 - r) / 25).clip(0, 1)
    sell = -((r - 75) / 25).clip(0, 1)
    return buy.where(up, sell).where(c.rolling(200).count() >= 200).where(r.notna())


def bollinger(p):
    return (-zscore(p.close, 20) / 2.5).clip(-1, 1)


def stochastic(p):
    lo, hi = p.low.rolling(14).min(), p.high.rolling(14).max()
    k = (100 * (p.close - lo) / (hi - lo).replace(0, np.nan)).rolling(3).mean()
    d = k.rolling(3).mean()
    return (((25 - k) / 25).clip(0, 1) * (k > d) - ((k - 75) / 25).clip(0, 1) * (k < d)).where(d.notna())


def stat_arb(p, n=60):
    """Avellaneda and Lee: strip out the market, model what is left as a
    mean-reverting (Ornstein-Uhlenbeck) process, trade its distance from fair."""
    r = np.log(p.close).diff()
    m = np.log(p.index).diff()
    mean_m, var_m = m.rolling(n).mean(), m.rolling(n).var().replace(0, np.nan)
    beta = (r.mul(m, axis=0).rolling(n).mean() - r.rolling(n).mean().mul(mean_m, axis=0)).div(var_m, axis=0) * n / (n - 1)
    resid = (r - beta.shift().mul(m, axis=0)).fillna(0).where(p.close.notna())
    x = resid.cumsum()
    lag = x.shift()
    mx, ml = x.rolling(n).mean(), lag.rolling(n).mean()
    b = ((x * lag).rolling(n).mean() - mx * ml) / ((lag ** 2).rolling(n).mean() - ml ** 2).replace(0, np.nan)
    a = mx - b * ml
    fair = a / (1 - b)
    noise = (x - a - b * lag).rolling(n).std()
    sigma = noise / np.sqrt((1 - b ** 2).clip(lower=1e-4))
    # Pure luck also looks as if it returns to fair. Only trade when it returns faster than
    # luck does nine times in ten (Dickey and Fuller's test).
    spread = ((lag ** 2).rolling(n).mean() - ml ** 2).clip(lower=0)
    left = ((x ** 2).rolling(n).mean() - mx ** 2 - b ** 2 * spread).clip(lower=0)
    sure = (b - 1) / np.sqrt(left / (n - 2) / spread.replace(0, np.nan))
    half_life = -np.log(2) / np.log(b.clip(1e-6, 0.99999))
    s = (-(x - fair) / sigma.replace(0, np.nan) / 2).clip(-1, 1)
    return s.where((b > 0) & (b < 1) & (half_life < 20) & (sure < LUCK), 0.0).where(beta.notna() & sigma.notna())


def reversal(p):
    r = np.log(p.close)
    vol = r.diff().rolling(60).std().replace(0, np.nan)
    return -rank_score(r.diff(5) / vol, p)


# ---------- volume and order flow ----------

def money_flow(p):
    span, volume = (p.high - p.low).replace(0, np.nan), busy_volume(p)
    pressure = ((2 * p.close - p.high - p.low) / span).fillna(0) * volume
    cmf = pressure.rolling(20).sum() / volume.rolling(20).sum().replace(0, np.nan)
    obv = (np.sign(p.close.diff()) * volume).fillna(0).cumsum()
    slope = (obv - obv.shift(20)) / volume.rolling(20).sum().replace(0, np.nan)
    return (0.5 * squash(4 * cmf) + 0.5 * squash(2 * slope)).where(p.close.notna())


def flow_imbalance(p):
    """Bulk volume classification (Easley, Lopez de Prado, O'Hara): infer how much
    of each day's volume was buying from the size of the price move."""
    d, volume = p.close.diff(), busy_volume(p)
    if p.swing is not None:  # the first candle of a day always moves most
        d = d.div(p.swing, axis=0)
    z = d / d.rolling(50).std().replace(0, np.nan)
    signed = np.tanh(z * 0.8) * volume  # close to 2*Phi(z)-1, much faster
    return squash(4 * signed.rolling(10).sum() / volume.rolling(10).sum().replace(0, np.nan))


def vwap(p, n=20):
    typical = (p.high + p.low + p.close) / 3
    v = (typical * p.volume).rolling(n).sum() / p.volume.rolling(n).sum().replace(0, np.nan)
    gap = (p.close - v) / atr(p).replace(0, np.nan)
    # Above the average buyer's price is healthy; far above it is stretched.
    return squash(gap) - 1.4 * squash((gap.abs() - 2.5).clip(lower=0)) * np.sign(gap)


# ---------- risk, pattern, value ----------

def low_volatility(p):
    return -rank_score(np.log(p.close).diff().rolling(126).std(), p)


def candles(p):
    o, h, l, c = p.open, p.high, p.low, p.close
    body, span = c - o, (h - l).replace(0, np.nan)
    po, pc, pb = o.shift(), c.shift(), body.shift()
    trend = np.sign(c.shift() - c.shift(6))
    lower, upper = np.minimum(o, c) - l, h - np.maximum(o, c)
    small = body.abs() < 0.35 * span
    bull = ((body > 0) & (pb < 0) & (c >= po) & (o <= pc) & (trend < 0)) * 0.9 \
        + (small & (lower > 0.6 * span) & (trend < 0)) * 0.6
    bear = ((body < 0) & (pb > 0) & (c <= po) & (o >= pc) & (trend > 0)) * 0.9 \
        + (small & (upper > 0.6 * span) & (trend > 0)) * 0.6
    raw = (bull - bear).clip(-1, 1)
    return (raw + 0.6 * raw.shift() + 0.3 * raw.shift(2)).clip(-1, 1).where(c.shift(6).notna())


@dataclass(frozen=True)
class Strategy:
    key: str
    label: str
    family: str  # trend | reversion | flow | factor
    run: Callable[[Panel], DF]
    idea: str


LIBRARY = [
    Strategy("ema_trend", "EMA trend + ADX", "trend", ema_trend, "20/50/200-day averages, trusted more when the trend is strong"),
    Strategy("ts_momentum", "Time-series momentum", "trend", ts_momentum, "1 to 12 month returns scaled by volatility, as managed futures funds do"),
    Strategy("xs_momentum", "Relative momentum", "trend", xs_momentum, "12-month winners against peers, skipping the latest month"),
    Strategy("high_52w", "52-week high", "trend", high_52w, "Stocks near their yearly high tend to keep outperforming"),
    Strategy("donchian", "Donchian breakout", "trend", donchian, "Position in the 55-day range, confirmed by volume"),
    Strategy("macd", "MACD", "trend", macd, "Whether short-term momentum is speeding up or fading"),
    Strategy("supertrend", "Supertrend", "trend", supertrend, "Volatility band that flips when the trend breaks"),
    Strategy("ichimoku", "Ichimoku cloud", "trend", ichimoku, "Price against the cloud and its two signal lines"),
    Strategy("kalman", "Kalman trend filter", "trend", kalman, "Estimates the hidden trend and how certain it is"),
    Strategy("squeeze", "Volatility squeeze", "trend", squeeze, "Direction of the move after a quiet spell ends"),
    Strategy("rsi2", "RSI(2) pullback", "reversion", rsi2, "Buys sharp dips in long-term uptrends"),
    Strategy("bollinger", "Bollinger reversion", "reversion", bollinger, "Distance from the 20-day mean in standard deviations"),
    Strategy("stochastic", "Stochastic turn", "reversion", stochastic, "Turns up from oversold, down from overbought"),
    Strategy("stat_arb", "Statistical arbitrage", "reversion", stat_arb, "Removes the market's move and trades the leftover mispricing"),
    Strategy("reversal", "Short-term reversal", "reversion", reversal, "Last week's biggest losers against peers often bounce"),
    Strategy("money_flow", "Money flow", "flow", money_flow, "Whether volume arrives on up moves or down moves"),
    Strategy("flow_imbalance", "Order-flow imbalance", "flow", flow_imbalance, "Estimates buyer against seller volume, a market-maker signal"),
    Strategy("vwap", "VWAP position", "flow", vwap, "Price against the average price institutions paid"),
    Strategy("low_volatility", "Low volatility", "factor", low_volatility, "Calmer stocks have paid more per unit of risk"),
    Strategy("candles", "Candlestick patterns", "factor", candles, "Engulfing bars, hammers and shooting stars"),
]
BY_KEY = {s.key: s for s in LIBRARY}


def compute(p: Panel, keys=None) -> dict[str, DF]:
    seen = p.close.notna() if p.member is None else p.close.notna() & p.member
    with np.errstate(all="ignore"):
        return {s.key: s.run(p).clip(-1, 1).where(seen) for s in LIBRARY if keys is None or s.key in keys}

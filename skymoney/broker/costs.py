"""What a trade really costs at Zerodha: every tax and fee, both sides.

Rates from zerodha.com/charges, read 29 December 2026. Income tax on profits is not
in `charges`: `income_tax` works it out once a year, the way the tax return does.
"""

from __future__ import annotations

RATES_AS_OF = "2026-12-29"
TXN, SEBI, GST = 0.0000307, 10 / 1e7, 0.18
DP_CHARGE = 15.34
# Tax on profits from listed shares: 20% when held up to a year, 12.5% beyond, each plus
# 4% cess. The first Rs 1.25 lakh a year of long-term profit is free. Surcharge is left out.
SHORT_TAX, LONG_TAX, FREE_LONG = 0.20 * 1.04, 0.125 * 1.04, 125_000.0
CASH_RATE, CASH_TAX = 0.06, 0.30 * 1.04  # idle money in a liquid fund, taxed as income in the top slab


def income_tax(short: float, long: float, owed: tuple[float, float] = (0.0, 0.0)) -> tuple[float, tuple[float, float]]:
    """(tax for one financial year, losses carried into the next). A short-term loss may
    also be set against long-term profit, but not the other way round."""
    short, long = short + owed[0], long + owed[1]
    if short < 0 < long:
        used = min(-short, long)
        short, long = short + used, long - used
    return SHORT_TAX * max(short, 0.0) + LONG_TAX * max(long - FREE_LONG, 0.0), (min(short, 0.0), min(long, 0.0))


def charges(kind: str, side: str, product: str, value: float) -> float:
    """Rupees charged for one executed order. Side is BUY or SELL."""
    buy = side == "BUY"
    if kind == "mf":
        return value * (0.00005 if buy else 0.00001)
    intraday = product == "MIS"
    brokerage = min(20.0, 0.0003 * value) if intraday else 0.0
    if kind == "bond":
        stt = 0.0
    elif kind == "etf" and not intraday:
        stt = 0.0 if buy else 0.00001 * value
    else:
        stt = (0.0 if buy else 0.00025 * value) if intraday else 0.001 * value
    stamp = (0.00003 if intraday else 0.00015) * value if buy else 0.0
    exchange = (TXN + SEBI) * value
    dp = DP_CHARGE if not buy and not intraday else 0.0
    return round(brokerage + stt + stamp + exchange + GST * (brokerage + exchange) + dp, 2)


def round_trip(kind: str, product: str, value: float, slippage_bps: float) -> float:
    """Buy and sell cost as a fraction of the trade value."""
    if value <= 0:
        return 0.0
    fees = charges(kind, "BUY", product, value) + charges(kind, "SELL", product, value)
    return fees / value + 2 * slippage_bps / 1e4


HEAVY, SHARE_OF_GAIN = 1.0, 25.0  # % of the trade, and % of the gain at the target. Costs above either are worth a warning


def weigh(kind: str, product: str, value: float, slippage_bps: float, gain_pct: float | None = None) -> dict:
    """What buying and selling back a trade of exactly this size costs. The fee for selling
    from the demat account is the same for any size, so it weighs most on small trades.
    `heavy` says that costs are high for it, and `small` that a larger trade would cure it.
    `better_from` is that larger amount."""
    def share(x: float) -> float:
        return 100 * round_trip(kind, product, x, slippage_bps)

    def heavy(x: float) -> bool:
        return share(x) > HEAVY or bool(gain_pct and gain_pct > 0 and share(x) > gain_pct * SHARE_OF_GAIN / 100)
    pct = share(value)
    out = {"value": round(value, 2), "rupees": round(value * pct / 100, 2), "pct": round(pct, 3), "of_gain": round(100 * pct / gain_pct, 1) if gain_pct and gain_pct > 0 else None,
           "heavy": value > 0 and heavy(value), "small": False, "better_from": None}
    most = 1e7
    if out["heavy"] and product != "MIS" and not heavy(most):  # same-day trades have no such fixed fee
        low, high = value, most
        while high > 1.01 * low:
            mid = (low * high) ** 0.5
            low, high = (mid, high) if heavy(mid) else (low, mid)
        step = 100 if high < 10_000 else 1_000
        out.update(small=True, better_from=float(-(-high // step) * step))
    return out

"""What a trade really costs at Zerodha: every tax and fee, both sides.

Rates from zerodha.com/charges, read 23 December 2026. Income tax on profits
is not included.
"""

from __future__ import annotations

RATES_AS_OF = "2026-12-23"
TXN, SEBI, GST = 0.0000307, 10 / 1e7, 0.18
DP_CHARGE = 15.34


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

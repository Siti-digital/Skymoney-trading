"""Bonds and mutual funds. They are not traded on charts, so they are judged on
yield, value against close peers, risk-adjusted return and consistency."""

from __future__ import annotations

import re
from datetime import date

import numpy as np
import pandas as pd

from .. import clock

# NSE shortens months in gold bond symbols, so SGBD31 and SGBDEC31 both occur.
MONTHS = {"JAN": 1, "J": 1, "FEB": 2, "FE": 2, "F": 2, "MAR": 3, "MR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JU": 6, "JUL": 7, "AUG": 8, "AU": 8,
          "SEP": 9, "SE": 9, "OCT": 10, "OC": 10, "NOV": 11, "NV": 11, "N": 11, "DEC": 12, "DC": 12, "DE": 12, "D": 12}


def _ytm(price: float, coupon: float, years: float) -> float | None:
    """Yield to maturity, twice-yearly coupons, solved by bisection."""
    if price <= 0 or years <= 0.05:
        return None
    n = max(1, round(years * 2))
    lo, hi = -0.05, 0.6
    for _ in range(60):
        y = (lo + hi) / 2
        d = 1 / (1 + y / 2)
        value = coupon / 2 * sum(d ** k for k in range(1, n + 1)) + 100 * d ** n
        lo, hi = (y, hi) if value > price else (lo, y)
    return (lo + hi) / 2


def bond_facts(symbol: str, close: float, today: date | None = None) -> dict:
    today = today or clock.now().date()
    m = re.match(r"^(\d{3,4})GS(\d{4})", symbol)
    if m:
        coupon, years = int(m[1]) / 100, int(m[2]) + 0.5 - (today.year + today.timetuple().tm_yday / 365)
        y = _ytm(close, coupon, years)
        return {"type": "gsec", "coupon": coupon, "years": round(years, 1), "ytm": y, "duration": round((1 - (1 + 0.07 / 2) ** (-2 * max(years, 0.5))) / 0.07, 1)}
    m = re.match(r"^SGB([A-Z]{1,3})(\d{2})", symbol)
    if m and m[1] in MONTHS:
        years = 2000 + int(m[2]) + MONTHS[m[1]] / 12 - (today.year + today.timetuple().tm_yday / 365)
        return {"type": "gold", "coupon": 2.5, "years": round(years, 1), "ytm": None}
    return {"type": "other", "coupon": None, "years": None, "ytm": None}


def judge_bonds(items: list[dict]) -> dict[str, dict]:
    """Rich or cheap against bonds of the same type and similar maturity."""
    facts = {i["symbol"]: bond_facts(i["symbol"], i["close"]) for i in items}
    gs = [(f["years"], f["ytm"]) for f in facts.values() if f["type"] == "gsec" and f["ytm"] is not None and f["years"] >= 2]
    curve = np.polyfit(*zip(*gs), 2 if len(gs) >= 8 else 0) if len(gs) >= 3 else None
    gold = [i["close"] for i in items if facts[i["symbol"]]["type"] == "gold"]
    gold_mid = float(np.median(gold)) if gold else None
    out = {}
    for i in items:
        f, crore, notes = facts[i["symbol"]], i["turnover"] / 1e7, []
        edge = 0.0
        if f["type"] == "gsec" and f["years"] < 2:
            f["ytm"] = None
            notes.append("Matures within two years. The exact date is not in the symbol, so its yield cannot be judged reliably")
        elif f["type"] == "gsec" and f["ytm"] is not None and curve is not None:
            gap = 1e4 * (f["ytm"] - float(np.polyval(curve, f["years"])))
            edge = np.clip(gap / 25, -1, 1)
            notes.append(f"Yields {100 * f['ytm']:.2f}% a year if held to maturity, {abs(gap):.0f} basis points {'above' if gap > 0 else 'below'} similar bonds")
            notes.append("Maturity month is estimated from the symbol")
        elif f["type"] == "gold" and gold_mid and len(gold) >= 3:
            gap = i["close"] / gold_mid - 1
            edge = np.clip(-gap / 0.03, -1, 1)
            notes.append(f"{abs(100 * gap):.1f}% {'dearer' if gap > 0 else 'cheaper'} than the typical gold bond, for the same gram of gold")
        else:
            notes.append("Terms could not be read from the symbol")
        if crore < 0.1:
            notes.append("Very little trading: expect trouble selling before maturity")
            edge -= 0.3
        buy = int(np.clip(round(50 + 40 * edge), 5, 95))
        out[i["symbol"]] = {**f, "ytm": None if f["ytm"] is None else round(100 * f["ytm"], 2), "buy": buy, "notes": notes}
    return out


def judge_fund(row: dict, history: list) -> dict | None:
    if len(history) < 200:
        return None
    s = pd.Series([v for _, v in history], index=pd.DatetimeIndex([date.fromordinal(d) for d, _ in history]))
    s = s[~s.index.duplicated()].iloc[-1300:]
    r = s.pct_change().dropna().clip(-0.2, 0.2)
    years = max((s.index[-1] - s.index[0]).days / 365.25, 0.5)
    cagr = (s.iloc[-1] / s.iloc[0]) ** (1 / years) - 1
    vol = float(r.std() * np.sqrt(252))
    fall = float((s / s.cummax() - 1).min())
    down = float(r.clip(upper=0).pow(2).mean() ** 0.5 * np.sqrt(252))
    roll = (s / s.shift(247) - 1).dropna()
    good = float((roll > 0.065).mean()) if len(roll) else None  # share of 1-year periods beating a fixed deposit
    sortino = (cagr - 0.065) / down if down > 0.002 else None
    rank = row["rank_score"]
    x = 0.55 * (2 * rank - 1) + 0.25 * float(np.tanh((sortino or 0) / 1.2)) + 0.2 * (2 * (good if good is not None else 0.5) - 1)
    return {"buy": int(np.clip(round(50 + 45 * x), 5, 95)), "cagr": round(100 * cagr, 1), "years": round(years, 1), "vol": round(100 * vol, 1),
            "fall": round(100 * fall, 1), "sortino": None if sortino is None else round(sortino, 2), "good_years": None if good is None else round(100 * good),
            "rank": round(100 * rank)}

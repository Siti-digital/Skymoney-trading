"""Company health check from published annual accounts, scored like a careful
reader of Screener.in would, but computed here so it can cover 200 companies."""

from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor

from .. import db

log = logging.getLogger("skymoney")
STRONG, WEAK = 70, 45


def _finite(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ratio(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def _cagr(new, old, years):
    return (new / old) ** (1 / years) - 1 if new and old and new > 0 and old > 0 and years > 0 else None


def _scale(x, bad, good):
    """Map a metric onto 0..1, where `good` may be above or below `bad`."""
    return None if x is None else min(1.0, max(0.0, (x - bad) / (good - bad)))


def _odd(facts: dict) -> bool:
    """Saved before currencies were noted, and the profit is not in the currency of the share price?"""
    i, profit = facts["info"], _at(facts["profit"], 0)
    return "currency" not in facts and bool(profit and profit > 0 and i.get("marketCap") and i.get("trailingPE") and i["marketCap"] / i["trailingPE"] / profit > 20)


def fetch(symbol: str) -> dict | None:
    """Raw facts for one company, kept for a week: accounts change quarterly."""
    key = f"fund:{symbol}"
    found = db.cache_get(key, 7 * 86400)
    if found is not None and not (found and _odd(found)):
        return found or None
    import yfinance as yf
    try:
        t = yf.Ticker(f"{symbol}.NS")
        info = t.info or {}
        income, balance, cash = t.income_stmt, t.balance_sheet, t.cashflow
    except Exception as exc:  # the library raises many types; one bad company must not stop a scan
        log.warning("Fundamentals failed: %s", type(exc).__name__)
        return db.cache_get(key, 120 * 86400) or None

    def line(table, *names):
        for name in names:
            if table is not None and name in getattr(table, "index", ()):
                values = [_finite(v) for v in table.loc[name].tolist()]
                if any(v is not None for v in values):
                    return values
        return []

    wanted = ("sector", "industry", "marketCap", "trailingPE", "priceToBook", "returnOnEquity", "returnOnAssets", "heldPercentInsiders",
              "heldPercentInstitutions", "dividendYield", "revenueGrowth", "earningsGrowth", "beta", "operatingMargins", "enterpriseToEbitda")
    facts = {
        "info": {k: info.get(k) if isinstance(info.get(k), str) else _finite(info.get(k)) for k in wanted},
        "currency": str(info.get("financialCurrency") or "INR")[:3], "ttm": _finite(info.get("netIncomeToCommon")),
        "years": [str(c)[:10] for c in getattr(income, "columns", [])],
        "sales": line(income, "Total Revenue", "Operating Revenue"), "ebit": line(income, "EBIT", "Operating Income", "Pretax Income"),
        "profit": line(income, "Net Income", "Net Income Common Stockholders"), "interest": line(income, "Interest Expense"),
        "gross": line(income, "Gross Profit"), "assets": line(balance, "Total Assets"), "equity": line(balance, "Stockholders Equity"),
        "debt": line(balance, "Total Debt"), "cur_assets": line(balance, "Current Assets"), "cur_liab": line(balance, "Current Liabilities"),
        "shares": line(balance, "Ordinary Shares Number", "Share Issued"), "ltd": line(balance, "Long Term Debt"),
        "ocf": line(cash, "Operating Cash Flow"), "fcf": line(cash, "Free Cash Flow"),
    }
    useful = bool(facts["sales"] or facts["info"].get("trailingPE"))
    db.cache_put(key, facts if useful else {})
    return facts if useful else None


def _at(values, i):
    return values[i] if values and len(values) > i else None


def piotroski(f: dict) -> tuple[int, int] | None:
    """Nine yes/no accounting checks. Returns (passed, checked)."""
    def r(a, b, i):
        return _ratio(_at(f[a], i), _at(f[b], i))
    pairs = [
        (r("profit", "assets", 0), 0), (_at(f["ocf"], 0), 0), (r("profit", "assets", 0), r("profit", "assets", 1)),
        (_at(f["ocf"], 0), _at(f["profit"], 0)), (r("ltd", "assets", 1), r("ltd", "assets", 0)),
        (r("cur_assets", "cur_liab", 0), r("cur_assets", "cur_liab", 1)),
        (r("gross", "sales", 0), r("gross", "sales", 1)), (r("sales", "assets", 0), r("sales", "assets", 1)),
    ]
    results = [a > b for a, b in pairs if a is not None and b is not None]
    if _at(f["shares"], 0) and _at(f["shares"], 1):
        results.append(f["shares"][0] <= f["shares"][1] * 1.01)
    return (sum(results), len(results)) if len(results) >= 5 else None


def assess(facts: dict | None, sector: str = "") -> dict:
    if not facts:
        return {"verdict": "Unknown", "score": None, "pillars": {}, "metrics": [], "flags": ["No accounts found for this company"], "coverage": 0}
    i = facts["info"]
    lender = sector in ("Banks", "Financial Services") or i.get("sector") == "Financial Services"
    sales, profit, equity, debt = facts["sales"], facts["profit"], facts["equity"], facts["debt"]
    years = min(3, len([v for v in sales if v]) - 1)
    sales_g = _cagr(_at(sales, 0), _at(sales, years), years) if years > 0 else i.get("revenueGrowth")
    profit_g = _cagr(_at(profit, 0), _at(profit, years), years) if years > 0 else i.get("earningsGrowth")
    roe = i.get("returnOnEquity") or _ratio(_at(profit, 0), _at(equity, 0))
    capital = (_at(facts["assets"], 0) or 0) - (_at(facts["cur_liab"], 0) or 0)
    roce = _ratio(_at(facts["ebit"], 0), capital) if capital > 0 and _at(facts["cur_liab"], 0) else None
    de = _ratio(_at(debt, 0), _at(equity, 0)) if (_at(equity, 0) or 0) > 0 else None
    interest = _at(facts["interest"], 0)
    cover = _ratio(_at(facts["ebit"], 0), abs(interest)) if interest else None
    # No interest is perfect only when it is known to be none. A blank line says nothing.
    no_interest = 1.0 if interest == 0 or (interest is None and de is not None and de < 0.02) else None
    earned = [(o, p) for o, p in zip(facts["ocf"][:3], profit[:3]) if o is not None and p is not None]
    total_profit = sum(p for _, p in earned)
    cash_conv = sum(o for o, _ in earned) / total_profit if earned and total_profit > 0 else None
    margin = _ratio(_at(facts["ebit"], 0), _at(sales, 0))
    pe, pb, roa = i.get("trailingPE"), i.get("priceToBook"), i.get("returnOnAssets")
    # A profit that stands still or shrinks makes any price expensive for its growth.
    peg = pe / (100 * max(profit_g, 0.001)) if pe and profit_g is not None else None
    # Growth into a loss has no percentage, but it is the worst kind.
    grown = 0.0 if (_at(profit, 0) or 0) < 0 else _scale(profit_g, 0.0, 0.2 if lender else 0.22)
    losses = sum(1 for p in profit[:4] if p is not None and p < 0)
    pio = piotroski(facts)

    if lender:  # borrowing is a bank's raw material, so debt ratios do not apply
        pillars = {
            "Quality": [_scale(roe, 0.05, 0.17), _scale(roa, 0.002, 0.018)],
            "Growth": [_scale(sales_g, 0.0, 0.18), grown],
            "Safety": [_scale(_ratio(_at(equity, 0), _at(facts["assets"], 0)), 0.04, 0.12), 1.0 if not losses else 0.0],
            "Value": [_scale(pb, 5, 1), _scale(pe, 40, 10)],
        }
        weights = {"Quality": 35, "Growth": 25, "Safety": 25, "Value": 15}
    else:
        pillars = {
            "Quality": [_scale(roce, 0.06, 0.22), _scale(roe, 0.05, 0.2), _scale(margin, 0.03, 0.2)],
            "Growth": [_scale(sales_g, 0.0, 0.18), grown],
            "Safety": [_scale(de, 2.0, 0.3), _scale(cover, 1.5, 8.0) if interest else no_interest, 1.0 if not losses else max(0.0, 0.5 - losses / 4)],
            "Cash": [_scale(cash_conv, 0.2, 0.95), 1.0 if (_at(facts["fcf"], 0) or 0) > 0 else 0.0 if facts["fcf"] else None],
            "Value": [_scale(pe, 80, 15) if pe else (0.0 if losses else None), _scale(peg, 3.5, 1.0)],
        }
        weights = {"Quality": 28, "Growth": 22, "Safety": 22, "Cash": 16, "Value": 12}
    done = {k: 100 * sum(v) / len(v) for k, xs in pillars.items() if (v := [x for x in xs if x is not None])}
    weight = sum(weights[k] for k in done)
    if weight < 50:
        return {"verdict": "Unknown", "score": None, "pillars": {k: round(v) for k, v in done.items()}, "metrics": [],
                "flags": ["Too few published figures to judge"], "coverage": weight}
    score = sum(weights[k] * v for k, v in done.items()) / weight
    if pio and pio[1] >= 7:
        score = 0.85 * score + 0.15 * 100 * pio[0] / pio[1]

    flags = []
    if losses:
        flags.append(f"Loss in {losses} of the last {min(4, len(profit))} years")
    if (_at(equity, 0) or 1) < 0:
        flags.append("Net worth is negative")
        score = min(score, 25)
    if not lender and de is not None and de > 1.5:
        flags.append(f"High debt: {de:.1f} times equity")
    if not lender and cover is not None and 0 < cover < 2:
        flags.append(f"Profit covers interest only {cover:.1f} times")
    if cash_conv is not None and not lender and cash_conv < 0.5:
        flags.append("Reported profit is not turning into cash")
    if i.get("heldPercentInsiders") is not None and i["heldPercentInsiders"] < 0.2 and not lender:
        flags.append("Low promoter and insider holding")
    if pe and pe > 80:
        flags.append(f"Expensive at {pe:.0f} times earnings")

    pct = lambda x: None if x is None else round(100 * x, 1)  # noqa: E731
    rnd = lambda x, n=1: None if x is None else round(x, n)  # noqa: E731
    metrics = [["ROE", pct(roe), "%"], ["Sales growth, 3y", pct(sales_g), "%"], ["Profit growth, 3y", pct(profit_g), "%"], ["P/E", rnd(pe), "x"],
               ["P/B", rnd(pb), "x"], ["Promoters and insiders", pct(i.get("heldPercentInsiders")), "%"]]
    metrics += [["ROA", pct(roa), "%"]] if lender else [
        ["ROCE", pct(roce), "%"], ["Operating margin", pct(margin), "%"], ["Debt to equity", rnd(de, 2), "x"],
        ["Interest cover", rnd(cover), "x"], ["Cash from profit, 3y", pct(cash_conv), "%"]]
    if pio:
        metrics.append(["Piotroski checks", f"{pio[0]} of {pio[1]}", ""])
    verdict = "Strong" if score >= STRONG and losses == 0 and done.get("Quality", 0) >= 50 else "Weak" if score < WEAK or losses >= 2 else "Average"
    return {"verdict": verdict, "score": round(score), "pillars": {k: round(v) for k, v in done.items()}, "metrics": metrics,
            "flags": flags, "coverage": weight, "sector": i.get("sector"), "beta": rnd(i.get("beta"), 2), "asof": _at(facts["years"], 0)}


def assess_many(items: list[dict], progress=None) -> dict[str, dict]:
    out = {}
    with ThreadPoolExecutor(6) as pool:
        for n, (item, facts) in enumerate(zip(items, pool.map(lambda x: fetch(x["symbol"]), items))):
            out[item["symbol"]] = assess(facts, item["sector"])
            if progress:
                progress(n + 1, len(items))
    return out


def headlines(symbol: str) -> list[dict]:
    key = f"news:{symbol}"
    found = db.cache_get(key, 3 * 3600)
    if found is None:
        import yfinance as yf
        found = []
        try:
            for n in (yf.Ticker(f"{symbol}.NS").news or [])[:8]:
                c = n.get("content") or {}
                if c.get("title"):
                    found.append({"title": str(c["title"])[:200], "date": str(c.get("pubDate", ""))[:10],
                                  "source": str((c.get("provider") or {}).get("displayName", ""))[:40]})
        except Exception as exc:
            log.warning("News failed: %s", type(exc).__name__)
        db.cache_put(key, found)
    return found

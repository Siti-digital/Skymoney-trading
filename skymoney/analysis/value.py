"""Fair value: roughly what a company is worth, beside what the market asks for it.

For information only. Nothing here touches votes, signals, plans or orders, and it
is not backtested: we do not have the accounts as they were known on past dates.

Two methods give a range each:
  Future cash   what owners could take out over the years, in today's money
  Similar firms what the market pays for the profit and net worth of companies alike
A third check turns the price around: how fast must profit grow to deserve it?
When the methods disagree, or the accounts cannot carry them, the answer is "Cannot say".
"""

from __future__ import annotations

import logging
import math
import statistics
import threading
import time
from datetime import date

from .. import clock, db

log = logging.getLogger("skymoney")

# The return an owner should ask for in a year. Large: the 10% market growth that the
# simulated futures assume, plus about 1.5% in dividends. Smaller companies are riskier.
RETURNS = ((1e12, 0.115), (3.5e11, 0.125), (0.0, 0.135))  # by market value in rupees
# Growth drifts to that of India's whole economy, about 10% a year before inflation is taken
# out: fast growers slow down and slow ones recover. Over the ten years after that it settles
# at what can last for ever. The 10% matches what the simulated futures assume of the market.
YEARS, ECONOMY = 10, 0.10
MORE, LATER = 10, 0.06
FASTEST = 0.18  # nobody is credited with growing faster than this at the start
SPREAD, STEP = 0.04, 0.005  # the range: growth 4 points either way, asked return half a point
ALIKE, NEAREST = 5, 15  # similar companies needed, and the most used: the nearest in size
APART = 1.25  # one method this far above the price and the other as far below: no answer
INSURANCE = "Their worth lies in policies sold years ago, which yearly accounts do not show"


def _good(xs, n: int) -> list[float] | None:
    out = list(xs[:n])
    return out if len(out) == n and all(x is not None for x in out) else None


def _growth(new: float, old: float, years: int) -> float:
    return (new / old) ** (1 / years) - 1


def path(start: float) -> list[float]:
    """Growth in each of the next twenty years."""
    return [start + (ECONOMY - start) * n / YEARS for n in range(YEARS)] + [ECONOMY + (LATER - ECONOMY) * n / MORE for n in range(MORE)]


def worth(profit: float, start: float, roe: float, ask: float) -> float:
    """Today's worth of what owners can take out. Growing needs money kept in the
    business: growth divided by the return on it. The rest is theirs."""
    total, scale = 0.0, 1.0
    for n, g in enumerate(path(start)):
        profit *= 1 + g
        scale /= 1 + ask
        good = roe + (max(ask, min(roe, 0.25)) - roe) * min(1.0, n / YEARS)  # rare returns get competed down
        total += scale * profit * (1 - min(1.0, max(0.0, g / good)))
    last = max(ask, min(roe, 0.25))
    return total + scale * profit * (1 + LATER) * (1 - LATER / last) / (ask - LATER)


def needed(price: float, profit: float, roe: float, ask: float) -> float | None:
    """The starting growth that makes `worth` equal the price, or None beyond 60%."""
    low, high = -0.3, 0.6
    if worth(profit, high, roe, ask) < price:
        return None
    for _ in range(40):
        mid = (low + high) / 2
        low, high = (mid, high) if worth(profit, mid, roe, ask) < price else (low, mid)
    return high


def average(start: float) -> float:
    """Growth a year over the first ten years."""
    total = 1.0
    for g in path(start)[:YEARS]:
        total *= 1 + g
    return total ** (1 / YEARS) - 1


# ---------- similar companies ----------

_memo: tuple = (0.0, None, [])
_lock = threading.Lock()


def _multiples(facts: dict) -> dict | None:
    """What the market pays for one company, as ratios. They need no currency."""
    i = facts["info"]
    pe, pb = i.get("trailingPE"), i.get("priceToBook")
    earned, worth_ = _good(facts["profit"], 3), _good(facts["equity"], 3)
    roe = statistics.mean(p / e for p, e in zip(earned, worth_)) if earned and worth_ and min(worth_) > 0 else None
    return {"size": i.get("marketCap") or 0.0, "industry": i.get("industry"), "sector": i.get("sector"), "pe": pe if pe and 0 < pe < 200 else None,
            "pb": pb / (100 * roe) if pb and pb > 0 and roe and roe > 0.02 else None}  # what is paid for each point of return on net worth


def known() -> dict[str, dict]:
    """Ratios of every company whose accounts were read in the past 60 days."""
    global _memo
    where = str(db.data_dir())
    with _lock:
        if _memo[1] != where or time.monotonic() - _memo[0] > 600:
            out = {}
            for r in db.rows("SELECT key, body FROM cache WHERE key LIKE 'fund:%' AND at>?", (time.time() - 60 * 86400,)):
                facts = db.json.loads(r["body"])
                if facts and (m := _multiples(facts)):
                    out[r["key"][5:]] = m
            _memo = (time.monotonic(), where, out)
        return _memo[2]


def forget() -> None:
    """New accounts were read, so look at them all again."""
    global _memo
    _memo = (0.0, None, [])


def _alike(symbol: str, facts: dict) -> tuple[list[dict], str]:
    """Companies of the same industry, or of the same sector when those are few."""
    i, others = facts["info"], {s: m for s, m in known().items() if s != symbol and (m["pe"] or m["pb"])}
    for kind in ("industry", "sector"):
        found = [m for m in others.values() if i.get(kind) and m[kind] == i[kind]]
        # A bank and a fund house share a sector and nothing else.
        if len(found) >= ALIKE * (1 if kind == "industry" else 2) and (kind == "industry" or i.get("sector") != "Financial Services"):
            size = i.get("marketCap") or 1.0
            return sorted(found, key=lambda m: abs(math.log(max(m["size"], 1.0) / size)))[:NEAREST], str(i[kind])
    return [], str(i.get("industry") or "")


def _peers(symbol: str, facts: dict, mine: dict, price: float) -> dict | None:
    found, name = _alike(symbol, facts)
    parts = []
    for key in ("pe", "pb"):
        theirs = [m[key] for m in found if m[key]]
        if mine[key] and len(theirs) >= ALIKE:
            q = statistics.quantiles(theirs, n=4, method="inclusive")
            parts.append([price * x / mine[key] for x in q])
    if not parts:
        return None
    low, mid, high = (statistics.mean(p[k] for p in parts) for k in range(3))
    return {"low": low, "mid": mid, "high": high, "count": len(found), "group": name, "pe": round(statistics.median([m["pe"] for m in found if m["pe"]] or [0]), 1) or None}


# ---------- the answer ----------

def _rate() -> float | None:
    """Rupees for one US dollar. A few Indian companies report in dollars."""
    found = db.cache_get("usdinr", 3 * 86400)
    if found is None:
        try:
            import yfinance as yf
            found = float(yf.Ticker("INR=X").fast_info["lastPrice"])
            if not 50 < found < 200:
                raise ValueError("not a sensible rate")
            db.cache_put("usdinr", found)
        except Exception as exc:
            log.warning("Dollar rate: %s", type(exc).__name__)
            found = db.cache_get("usdinr", 90 * 86400)
    return found


def _unfit(facts: dict, today: date) -> str:
    """Why these accounts cannot carry a value, or ""."""
    i, profit, sales, equity = facts["info"], _good(facts["profit"], 3), _good(facts["sales"], 3), _good(facts["equity"], 3)
    if "Insurance" in str(i.get("industry")) and "Broker" not in str(i.get("industry")):
        return INSURANCE
    if not profit or not sales or not equity or min(sales) <= 0:
        return "It needs three full years of accounts, and fewer were found"
    if (today - date.fromisoformat(facts["years"][0])).days > 640:
        return f"The newest yearly accounts are old, to {facts['years'][0]}"
    if min(profit) <= 0:
        return "It made a loss in the past three years, so there is no steady profit to value"
    if min(equity) <= 0:
        return "Its net worth is negative"
    every = [p for p in facts["profit"][:4] if p is not None]
    if any(new < 0.6 * old for new, old in zip(every, every[1:])) or every[-1] <= 0:
        return "Its profit swings too much from year to year to say what a normal year is"
    if not i.get("trailingPE"):
        return "No profit is known for the past twelve months"
    return ""


def brief(v: dict) -> dict:
    """What the AI is told. It explains these figures and may not make new ones."""
    keep = ("price", "low", "high", "past_growth", "needed_growth", "return_asked", "pe")
    return {"verdict": v["verdict"], "why": v["why"], **{k: v[k] for k in keep if v.get(k) is not None}, **({"similar_companies_pe": v["peers"]["pe"]} if v.get("peers") else {})}


def _round(x: float) -> float:
    """Three figures are already more than this estimate deserves."""
    return float(f"{x:.3g}")


def assess(symbol: str, facts: dict | None, price: float, mcap: float, close: float, today: date | None = None) -> dict:
    """`mcap` and `close` are NSE's market value and the price it was taken at."""
    none = lambda why, **kw: {"verdict": "Cannot say", "why": why, "price": price, "low": None, "high": None, **kw}  # noqa: E731
    if not facts:
        return none("No accounts were found for this company")
    if not (price > 0 and mcap > 0 and close > 0):
        return none("Its market value is not known")
    why = _unfit(facts, today or clock.now().date())
    if why:
        return none(why)
    i = facts["info"]
    rupees = {"INR": 1.0, "USD": _rate()}.get(facts.get("currency") or "INR")
    if not rupees:
        return none(f"Its accounts are in {facts.get('currency')}, and no exchange rate is known")
    shares = mcap / close
    profit, sales, equity = ([rupees * x for x in facts[k][:3]] for k in ("profit", "sales", "equity"))
    # The past twelve months, from the price paid for them. Yahoo's own price is a few days old at most.
    recent = rupees * facts["ttm"] if facts.get("ttm") else (i.get("marketCap") or mcap) / i["trailingPE"]
    if not 0.5 < recent / profit[0] < 2:
        return none("Profit of the past twelve months is far from the last yearly accounts. Something big has changed, so past years say little")
    margin = statistics.mean(p / s for p, s in zip(profit, sales))
    base = statistics.mean((recent, margin * sales[0]))  # half the latest profit, half a normal year at today's sales
    roe = min(0.6, max(0.03, statistics.mean(p / e for p, e in zip(profit, equity))))
    n = len(v) - 1 if (v := [x for x in facts["profit"][:4] if x is not None]) else 2
    n = min(n, len([x for x in facts["sales"][:4] if x]) - 1)
    grown = [_growth(facts[k][0], facts[k][n], n) for k in ("sales", "profit")]
    past = statistics.mean(grown)
    lender = any(w in str(i.get("industry")) for w in ("Bank", "Credit", "Mortgage"))
    start = min(FASTEST, max(0.0, past), roe if lender else FASTEST)  # a lender can only grow as fast as its net worth
    ask = next(r for least, r in RETURNS if mcap >= least)
    each = lambda g, a: worth(base, g, roe, a) / shares  # noqa: E731
    cash = {"low": each(max(-0.02, start - SPREAD), ask + STEP), "mid": each(start, ask), "high": each(min(FASTEST + SPREAD, start + SPREAD), ask - STEP)}
    need = needed(price * shares, base, roe, ask)
    mine = _multiples(facts)
    if mine["pe"]:
        mine["pe"] = price * shares / recent
    if mine["pb"]:
        mine["pb"] *= price * shares / i["marketCap"] if i.get("marketCap") else 1.0
    peers = _peers(symbol, facts, mine, price)
    out = {"price": price, "asof": facts["years"][0], "pe": round(price * shares / recent, 1), "return_asked": round(100 * ask, 1), "growth_used": round(100 * average(start), 1),
           "past_growth": round(100 * past, 1), "past_years": n, "needed_growth": round(100 * average(need), 1) if need is not None else None, "needed_most": round(100 * average(0.6)),
           "cash": {k: _round(v) for k, v in cash.items()}, "peers": peers and {k: _round(v) if k in ("low", "mid", "high") else v for k, v in peers.items()}}
    if not peers:
        return none(f"Fewer than {ALIKE} similar companies have been analysed, so there is nothing to compare it with. Analyse more shares of its section first", **out)
    low, high = ((cash[k] + peers[k]) / 2 for k in ("low", "high"))
    ups = [x["mid"] / price for x in (cash, peers)]
    span = {"low": _round(low), "high": _round(high)}
    clash = none("The two methods disagree: one finds the share cheap, the other finds it expensive", **out)
    if max(ups) > APART and min(ups) < 1 / APART:
        return clash
    if price < low:
        return {**out, **span, "verdict": "Undervalued", "why": "The price is below the range of the two methods together"} if min(ups) > 1 else clash
    if price > high:
        return {**out, **span, "verdict": "Overvalued", "why": "The price is above the range of the two methods together"} if max(ups) < 1 else clash
    return {**out, **span, "verdict": "Fairly valued", "why": "The price is inside the range of the two methods together"}

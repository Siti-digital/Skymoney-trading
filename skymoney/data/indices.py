"""Market indices: every NSE index from its daily file, plus the main BSE ones.

The table names each index the way each price source spells it, so the popular
ones update through the day. The rest show their last close.
"""

from __future__ import annotations

import re
import time
from datetime import date

import pandas as pd

from .. import clock, db
from ..net import NetError, get
from . import feeds, universe

# name in NSE's file, Yahoo ticker, Upstox name, Kite name
_NSE = """
Nifty 50|^NSEI|Nifty 50|NIFTY 50
Nifty Bank|^NSEBANK|Nifty Bank|NIFTY BANK
Nifty Next 50|^NSMIDCP|Nifty Next 50|NIFTY NEXT 50
India VIX|^INDIAVIX|India VIX|INDIA VIX
Nifty 100|^CNX100|Nifty 100|NIFTY 100
Nifty 200|^CNX200|Nifty 200|NIFTY 200
Nifty 500|^CRSLDX|Nifty 500|NIFTY 500
Nifty Midcap 50|^NSEMDCP50|Nifty Midcap 50|NIFTY MIDCAP 50
NIFTY Midcap 100|NIFTY_MIDCAP_100.NS|NIFTY MIDCAP 100|NIFTY MIDCAP 100
Nifty Midcap 150|NIFTYMIDCAP150.NS|NIFTY MIDCAP 150|NIFTY MIDCAP 150
NIFTY Smallcap 100|^CNXSC|NIFTY SMLCAP 100|NIFTY SMLCAP 100
Nifty Smallcap 250|NIFTYSMLCAP250.NS|NIFTY SMLCAP 250|NIFTY SMLCAP 250
Nifty Financial Services|NIFTY_FIN_SERVICE.NS|Nifty Fin Service|NIFTY FIN SERVICE
Nifty IT|^CNXIT|Nifty IT|NIFTY IT
Nifty Auto|^CNXAUTO|Nifty Auto|NIFTY AUTO
Nifty FMCG|^CNXFMCG|Nifty FMCG|NIFTY FMCG
Nifty Pharma|^CNXPHARMA|Nifty Pharma|NIFTY PHARMA
Nifty Healthcare Index|NIFTY_HEALTHCARE.NS|NIFTY HEALTHCARE|NIFTY HEALTHCARE
Nifty Metal|^CNXMETAL|Nifty Metal|NIFTY METAL
Nifty Realty|^CNXREALTY|Nifty Realty|NIFTY REALTY
Nifty Energy|^CNXENERGY|Nifty Energy|NIFTY ENERGY
Nifty Oil & Gas|NIFTY_OIL_AND_GAS.NS|NIFTY OIL AND GAS|NIFTY OIL AND GAS
Nifty Media|^CNXMEDIA|Nifty Media|NIFTY MEDIA
Nifty PSU Bank|^CNXPSUBANK|Nifty PSU Bank|NIFTY PSU BANK
Nifty Private Bank|NIFTY_PVT_BANK.NS|Nifty Pvt Bank|NIFTY PVT BANK
Nifty Consumer Durables|NIFTY_CONSR_DURBL.NS|NIFTY CONSR DURBL|NIFTY CONSR DURBL
Nifty Infrastructure|^CNXINFRA|Nifty Infra|NIFTY INFRA
Nifty Commodities|^CNXCMDT|Nifty Commodities|NIFTY COMMODITIES
Nifty India Consumption|^CNXCONSUM|Nifty Consumption|NIFTY CONSUMPTION
Nifty Services Sector|^CNXSERVICE|Nifty Serv Sector|NIFTY SERV SECTOR
Nifty PSE|^CNXPSE|Nifty PSE|NIFTY PSE
Nifty MNC|^CNXMNC|Nifty MNC|NIFTY MNC
"""
_BSE = """
BSE SENSEX|^BSESN|SENSEX|SENSEX
BSE Bankex|BSE-BANK.BO|BANKEX|BANKEX
BSE 100|BSE-100.BO|BSE100|BSE100
BSE 200|BSE-200.BO|BSE200|BSE200
BSE 500|BSE-500.BO|BSE500|BSE500
BSE IT|BSE-IT.BO|BSEIT|BSE IT
BSE Auto|BSE-AUTO.BO|AUTO|AUTO
BSE Healthcare|BSE-HC.BO|BSEHC|BSE HC
BSE Metal|BSE-METAL.BO|METAL|METAL INDEX
BSE Capital Goods|BSE-CG.BO|BSECG|BSE CG
BSE Consumer Durables|BSE-CD.BO|BSECD|BSE CD
BSE Oil & Gas|BSE-OILGAS.BO|OILGAS|OILGAS
BSE Power|BSE-POWER.BO|POWER|POWER
BSE Realty|BSE-REALTY.BO|REALTY|REALTY
BSE PSU|BSE-PSU.BO|BSEPSU|BSEPSU
BSE Teck|BSE-TECK.BO|TECK|TECK
"""


def _table(text: str, exchange: str) -> list[dict]:
    out = []
    for line in text.strip().splitlines():
        name, yahoo, upstox, kite = line.split("|")
        out.append({"name": name, "symbol": yahoo, "kind": "index", "exchange": exchange, "upstox": f"{exchange}_INDEX|{upstox}", "kite": f"{exchange}:{kite}"})
    return out


LIVE = _table(_NSE, "NSE") + _table(_BSE, "BSE")
NIFTY = LIVE[0]
SENSEX = next(i for i in LIVE if i["symbol"] == "^BSESN")
_FIRST = {n: i for i, n in enumerate(("nifty 50", "bse sensex", "nifty bank", "nifty next 50", "nifty financial services", "india vix"))}
BROAD = re.compile(r"(nifty|bse)\s*(\d+|next 50|next 100|(midcap|smallcap|microcap|largemidcap|midsmallcap)\s*\d+|midcap select|total market)", re.I)
STYLE = ("alpha", "beta", "volatility", "momentum", "quality", "value", "equal weight", "dividend", "growth", "multifactor", "esg", "shariah", "ahimsa", "liquid", "equal-cap")
TOOLS = ("inverse", "leverage", "futures", "arbitrage", "usd", "vix")


def _group(name: str) -> str:
    n = name.lower()
    if "g-sec" in n or "bond" in n or "1d rate" in n:
        return "Bonds"
    if any(w in n for w in TOOLS):
        return "Volatility and derivatives"
    if any(w in n for w in STYLE):
        return "Strategy"
    if BROAD.fullmatch(n) or n == "bse sensex":
        return "Broad market"
    return "Sector and theme"


def _daily() -> dict:
    day = universe.latest_bhav()["day"]

    def build():
        raw = get(f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{date.fromisoformat(day):%d%m%Y}.csv")
        out = {}
        for r in universe._csv(raw):
            close = universe._num(r.get("Closing Index Value"))
            if r.get("Index Name") and close > 0:
                out[r["Index Name"]] = [close, universe._num(r.get("Change(%)")), *(universe._num(r.get(k)) or None for k in ("P/E", "P/B", "Div Yield"))]
        if not out:
            raise ValueError("NSE's index file came back empty")
        return {"day": day, "rows": out}
    return universe._cached(f"indices:{day}", 6, build)  # bond indices join the file later in the evening


def nifty_bar(day: date) -> list[float] | None:
    """NSE's official NIFTY 50 bar for one day, or None if the market was shut."""
    key = f"nifty_bar:{day}"
    hit = db.cache_get(key, 3650 * 86400)
    if hit is not None:
        return hit or None
    try:
        raw = get(f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv", retries=1)
    except NetError as exc:
        if exc.status == 404 and (clock.now().date() - day).days > 3:
            db.cache_put(key, [])  # a holiday stays a holiday
        return None
    for r in universe._csv(raw):
        if r.get("Index Name") == "Nifty 50":
            bar = [universe._num(r.get(f"{k} Index Value")) for k in ("Open", "High", "Low", "Closing")]
            if min(bar) > 0:
                db.cache_put(key, [*bar, 0.0])
                return [*bar, 0.0]
    return None


_memo: tuple = (0.0, None)


def settled(item: dict, q, look: bool = True) -> tuple[float, float | None, str] | None:
    """Value, day change and time of an index. NSE's official close replaces the
    feed's last tick once it is out, and corrects the feed's previous close.
    Without `look` it uses only what is already known, and never waits."""
    global _memo
    if look and time.time() - _memo[0] > 60:
        try:
            daily = _daily()
            _memo = (time.time(), (daily["day"], {n.lower(): r for n, r in daily["rows"].items()}))
        except (NetError, ValueError):
            _memo = (time.time(), None)
    day, official = _memo[1] or ("", {})
    row = official.get(item["name"].lower()) if item["exchange"] == "NSE" else None
    if not q:
        return (row[0], row[1], day) if row else None
    at = pd.Timestamp.fromtimestamp(q.ts, clock.IST).strftime("%Y-%m-%d %H:%M")
    if row and at[:10] <= day:
        return row[0], row[1], day
    prev = row[0] if row else q.prev_close
    return q.price, 100 * (q.price / prev - 1) if prev else None, at


def names() -> list[str]:
    try:
        daily = list(_daily()["rows"])
    except (NetError, ValueError):
        daily = [i["name"] for i in LIVE if i["exchange"] == "NSE"]
    return daily + [i["name"] for i in LIVE if i["exchange"] == "BSE"]


def rows() -> list[dict]:
    """Every index, best known first. Prices come from the chosen feed where it
    has them, and from NSE's daily file otherwise."""
    try:
        daily = _daily()
    except (NetError, ValueError):
        daily = {"day": "", "rows": {}}
    live = {i["name"].lower(): i for i in LIVE}
    feed = feeds.active()
    quotes = feeds.quotes(LIVE, 5 if feed.realtime else 90)
    out = []
    for name in dict.fromkeys([*daily["rows"], *(i["name"] for i in LIVE)]):
        close, day, pe, pb, dy = daily["rows"].get(name, (None, None, None, None, None))
        item = live.get(name.lower())
        q = quotes.get(item["symbol"]) if item else None
        at = daily["day"]
        if q:
            close, day, at = settled(item, q)
        if close is None:
            continue
        out.append({"symbol": name, "name": name, "sector": _group(name), "kind": "index", "exchange": item["exchange"] if item else "NSE", "price": close,
                    "day": day, "pe": pe, "pb": pb, "dy": dy, "at": at, "chart": bool(item)})
    broad = {"Broad market": 0, "Sector and theme": 1, "Strategy": 2, "Volatility and derivatives": 3, "Bonds": 4}
    return sorted(out, key=lambda r: (_FIRST.get(r["name"].lower(), 99), not r["chart"], broad[r["sector"]]))


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(index|tri|the|s&p|bse(?= sensex))\b", "", text.lower()))


def detail(name: str) -> dict:
    if name not in names():
        raise ValueError("Unknown index")
    from . import prices
    item = next((i for i in LIVE if i["name"].lower() == name.lower()), None)
    out = {"candles": [], "etfs": []}
    if item:
        f = prices.load([item["symbol"]]).get(item["symbol"])
        if f is not None:
            out["candles"] = [[d.date().isoformat(), *(round(float(x), 2) for x in v[:4]), int(v[4])] for d, v in zip(f.index[-260:], f.iloc[-260:].to_numpy())]
    want, under = _plain(name), universe.etf_list()
    out["etfs"] = [{"symbol": r["symbol"], "name": r["name"]} for r in universe.members("etf") if _plain(under.get(r["symbol"], {}).get("underlying", "")) == want][:6]
    return out



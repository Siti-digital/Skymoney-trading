"""Which instruments belong to each section, from NSE and AMFI public files."""

from __future__ import annotations

import csv
import io
import logging
import re
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from .. import clock, config, db
from ..net import NetError, get

SEGMENTS = {
    "large": "Large cap", "mid": "Mid cap", "small": "Small cap", "penny": "Penny stocks",
    "etf": "ETFs", "bond": "Bonds", "mf": "Mutual funds", "new": "New arrivals",
}
# SEBI's size groups: the 100 largest companies, the next 150, then everyone else.
SIZE = {"large": (0, 100), "mid": (100, 250), "small": (250, None)}
# NSE's own industry tags have no "Banks" or "Defence", so sector indices add them.
EXTRA_SECTORS = {
    "Banks": ("ind_niftybanklist", "ind_niftypsubanklist", "ind_nifty_privatebanklist"),
    "Defence": ("ind_niftyindiadefence_list",),
}
SECTOR_ALIASES = {"Automobile and Auto Components": "Automobile", "Information Technology": "IT"}
# Yahoo classifies the ~1,900 smaller companies that NSE's own lists leave out.
YAHOO_SECTORS = {"Technology": "IT", "Healthcare": "Healthcare", "Financial Services": "Financial Services", "Industrials": "Industrials",
                 "Consumer Cyclical": "Consumer Discretionary", "Consumer Defensive": "Fast Moving Consumer Goods", "Basic Materials": "Materials",
                 "Energy": "Oil Gas & Consumable Fuels", "Utilities": "Power", "Real Estate": "Realty", "Communication Services": "Media and Telecom"}
BOND_SERIES = {"GS": "Government bond", "GB": "Sovereign gold bond"}
SYMBOL = re.compile(r"^[A-Z0-9&_-]{1,30}$")

log = logging.getLogger("skymoney")
_lock = threading.Lock()
stale: set[str] = set()  # lists that could not be refreshed, so an older copy is in use


def _csv(raw: bytes) -> list[dict]:
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")), skipinitialspace=True)
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items() if not isinstance(v, list)} for row in reader]


def _num(text) -> float:
    try:
        return float(str(text).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _cached(key: str, hours: float, build):
    found = db.cache_get(key, db.limit(hours * 3600))
    if found is not None:
        return found
    try:
        stale.discard(key)
        value = build()
    except (NetError, zipfile.BadZipFile, KeyError, ValueError):
        old = db.cache_get(key, 45 * 86400)  # an older copy beats no copy
        if old is None:
            raise
        stale.add(key)
        return old
    db.cache_put(key, value)
    return value


def index_members(name: str) -> list[dict]:
    def build():
        rows = _csv(get(f"https://niftyindices.com/IndexConstituent/{name}.csv"))
        out = [{"symbol": r["Symbol"], "name": r["Company Name"], "sector": r["Industry"], "isin": r["ISIN Code"]}
               for r in rows if SYMBOL.match(r.get("Symbol", ""))]
        if not out:
            raise ValueError(f"{name} came back empty")
        return out
    return _cached(f"index:{name}", 72, build)


def listed_equities() -> dict[str, dict]:
    def build():
        out = {}
        for r in _csv(get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv")):
            if SYMBOL.match(r.get("SYMBOL", "")):
                out[r["SYMBOL"]] = {"name": r["NAME OF COMPANY"], "isin": r["ISIN NUMBER"], "listed": r["DATE OF LISTING"]}
        return out
    return _cached("equity_l", 24, build)


def etf_list() -> dict[str, dict]:
    def build():
        out = {}
        for r in _csv(get("https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv")):
            if SYMBOL.match(r.get("Symbol", "")):
                out[r["Symbol"]] = {"name": r.get("SecurityName", ""), "isin": r.get("ISINNumber", ""),
                                    "underlying": r.get("Underlying Asset", "")}
        return out
    return _cached("etf_l", 72, build)


def _bhav(day: date) -> list[dict] | None:
    """Everything traded on `day`, or None if the market was shut or the file is not out yet."""
    try:
        raw = get(f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv", retries=1)
    except NetError as exc:
        if exc.status in (403, 404):
            return None
        raise
    rows = _csv(raw)
    # On a holiday NSE may publish the day before under the holiday's name, so believe the date inside.
    inside = rows[0].get("DATE1", "") if rows else ""
    return None if inside and datetime.strptime(inside, "%d-%b-%Y").date() != day else rows


def _row(r: dict) -> dict:
    return {"series": r["SERIES"], "open": _num(r["OPEN_PRICE"]), "high": _num(r["HIGH_PRICE"]), "low": _num(r["LOW_PRICE"]),
            "close": _num(r["CLOSE_PRICE"]), "prev": _num(r["PREV_CLOSE"]), "volume": _num(r["TTL_TRD_QNTY"]), "turnover": _num(r["TURNOVER_LACS"]) * 1e5,
            "delivery": _num(r["DELIV_PER"])}


_looking = [0.0, None]  # when we last checked for a missing daily file, and the thread doing it


def latest_bhav() -> dict:
    """Latest end-of-day file: every traded NSE security with turnover and delivery share.
    After a holiday, or while the new file is late, the one before is used at once and
    a background thread looks again every half hour."""
    want = clock.last_close_time().date()

    def build():
        day = want
        for _ in range(9):
            rows = _bhav(day)
            if rows:
                keep = {f"{r['SYMBOL']}|{r['SERIES']}": _row(r) for r in rows
                        if r["SERIES"] in ("EQ", "BE", "BZ", "SM", "ST", *BOND_SERIES) and SYMBOL.match(r["SYMBOL"])}
                return {"day": day.isoformat(), "rows": keep}
            day = clock.previous_weekday(day)
        raise ValueError("NSE end-of-day file is not available")
    with _lock:
        found = _cached(f"nse_file:{want}", 24 * 5, build)
        if found["day"] != want.isoformat():  # a holiday, or the file is late: look again every half hour
            idle = _looking[1] is None or not _looking[1].is_alive()
            if idle and time.monotonic() - _looking[0] > 1800 and db.cache_get(f"nse_file:{want}", 1800) is None:
                def look():
                    try:
                        _cached(f"nse_file:{want}", 0.5, build)
                    except Exception as exc:
                        log.warning("NSE's daily file: %s", type(exc).__name__)
                _looking[:] = [time.monotonic(), threading.Thread(target=look, daemon=True)]
                _looking[1].start()
        return found


def day_file(day: date) -> dict | None:
    """One past session of ordinary shares, or None if the market was shut that day."""
    rows = _bhav(day)
    return {f"{r['SYMBOL']}|{r['SERIES']}": _row(r) for r in rows if r["SERIES"] in ("EQ", "BE") and SYMBOL.match(r["SYMBOL"])} if rows else None


def market_caps() -> dict[str, float]:
    """Company sizes. NSE publishes this file a little after the prices, so the one of the day before will do."""
    day = date.fromisoformat(latest_bhav()["day"])

    def build():
        at = day
        for left in range(5, -1, -1):
            try:
                raw = get(f"https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{at:%d%m%y}.zip")
                break
            except NetError as exc:
                if exc.status not in (403, 404) or not left:
                    raise
                at = clock.previous_weekday(at)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            info = next(i for i in z.infolist() if i.filename.lower().startswith("mcap"))
            if info.file_size > 20_000_000:
                raise ValueError("Market cap file is larger than expected")
            rows = _csv(z.read(info))
        return {r["Symbol"]: _num(r["Market Cap(Rs.)"]) for r in rows if _num(r["Market Cap(Rs.)"]) > 0}
    return _cached(f"mcap:{day}", 24 * 10, build)


def _sector_tags() -> dict[str, str]:
    tags = {}
    for sector, names in EXTRA_SECTORS.items():
        for name in names:
            try:
                for row in index_members(name):
                    tags[row["symbol"]] = sector
            except (NetError, ValueError):
                pass
    return tags


def _industry_map() -> dict[str, str]:
    try:
        return {r["symbol"]: r["sector"] for r in index_members("ind_niftytotalmarket_list")}
    except (NetError, ValueError):
        return {}


def _listing_day(text: str) -> date | None:
    try:
        return datetime.strptime(text.title(), "%d-%b-%Y").date()
    except ValueError:
        return None


def members(segment: str) -> list[dict]:
    """All instruments in a section, best-ranked first."""
    if segment not in SEGMENTS:
        raise ValueError("Unknown section")
    if segment == "mf":
        from . import funds
        return funds.members()
    bhav = latest_bhav()["rows"]
    if segment == "etf":
        out = [{"symbol": s, "name": i["name"], "sector": _etf_group(f"{i['underlying']} {i['name']}"), "isin": i["isin"],
                "kind": "etf", **_pick(bhav.get(f"{s}|EQ"))} for s, i in etf_list().items() if f"{s}|EQ" in bhav]
        return sorted(out, key=lambda r: -r["turnover"])
    if segment == "bond":
        out = [{"symbol": key.split("|")[0], "name": bond_name(key.split("|")[0], r["series"]), "sector": BOND_SERIES[r["series"]],
                "isin": "", "kind": "bond", **_pick(r)} for key, r in bhav.items() if r["series"] in BOND_SERIES]
        return sorted(out, key=lambda r: -r["turnover"])

    caps, tags, listed = market_caps(), _sector_tags(), listed_equities()
    industry, etfs = _industry_map(), etf_list()
    learned = {**(db.cache_get("sectors_yahoo", 400 * 86400) or {}), **(db.cache_get("sectors_learned", 400 * 86400) or {})}
    base = [{"symbol": s, "name": i["name"], "isin": i["isin"], "sector": industry.get(s) or learned.get(s, "Unclassified"), "listed": i["listed"]}
            for s, i in listed.items() if s not in etfs]
    out = []
    limit = config.get("penny_price")
    since = clock.now().date() - timedelta(days=config.get("new_listing_days"))
    for r in base:
        s = r["symbol"]
        row = bhav.get(f"{s}|EQ") or bhav.get(f"{s}|BE")
        if not row or row["close"] <= 0:
            continue
        if segment == "penny" and not row["close"] < limit:
            continue
        if segment == "new":
            day = _listing_day(r["listed"])
            if not day or day < since:
                continue
        sector = tags.get(s) or SECTOR_ALIASES.get(r["sector"], r["sector"])
        out.append({"symbol": s, "name": r["name"], "sector": sector, "isin": r["isin"], "kind": "equity",
                    "listed": listed.get(s, {}).get("listed", ""), "mcap": caps.get(s, 0.0), **_pick(row)})
    # Penny stocks rank by money traded: size means little if you cannot get out.
    rank = "turnover" if segment == "penny" else "mcap"
    out.sort(key=lambda r: -r[rank])
    first, last = SIZE.get(segment, (0, None))
    return out[first:last]


_badges: list = [None, {}]


def badges() -> dict[str, dict]:
    """{symbol: {size, also}} for everything on NSE. `size` is its section by size or kind, and
    `also` says if it is a penny stock or a new arrival as well."""
    key = (latest_bhav()["day"], config.get("penny_price"), config.get("new_listing_days"), db.refresh_from)
    if _badges[0] != key:
        out = {r["symbol"]: {"size": s, "also": []} for s in ("bond", "etf", *SIZE) for r in members(s)}
        for s in ("penny", "new"):
            for r in members(s):
                if r["symbol"] in out:
                    out[r["symbol"]]["also"].append(s)
        _badges[:] = [key, out]
    return _badges[1]


def swings(symbol: str) -> bool:
    """Whether a new longer trade in this share starts with a stop that counts at the closing
    price. That was tested on small caps, and not on penny stocks."""
    if not config.get("closing_small"):
        return False
    try:
        found = badges().get(symbol)
    except Exception as exc:  # without the lists the stop counts at once, as everywhere else
        log.warning("Size of a share: %s", type(exc).__name__)
        return False
    return bool(found) and found["size"] == "small" and "penny" not in found["also"]


def risky(symbol: str, price: float) -> str:
    """Whether a share is a penny stock or a new arrival, in whatever section it was found, or "".
    Making those two sections smaller in Settings does not get round it, and a share whose age
    is not known counts as new."""
    if price < max(config.get("penny_price"), config.SPEC["penny_price"][0]):
        return "Penny stock"
    try:
        day = _listing_day((listed_equities().get(symbol) or {}).get("listed", ""))
    except Exception:
        day = None
    if not day:
        return "Share whose listing date is not known"
    young = max(config.get("new_listing_days"), config.SPEC["new_listing_days"][0])
    return "New arrival" if day >= clock.now().date() - timedelta(days=young) else ""


def classify(max_days: float = 30) -> bool:
    """Look up every company's sector in bulk. True if anything new was saved."""
    if db.cache_get("sectors_yahoo", max_days * 86400) is not None:
        return False
    import yfinance as yf

    def load(sector: str) -> dict[str, str]:
        found, offset = {}, 0
        while offset < 5000:
            page = yf.screen(yf.EquityQuery("and", [yf.EquityQuery("eq", ["exchange", "NSI"]), yf.EquityQuery("eq", ["sector", sector])]),
                             size=250, offset=offset, sortField="ticker", sortAsc=True)
            found.update({q["symbol"].removesuffix(".NS"): YAHOO_SECTORS[sector] for q in page["quotes"]})
            offset += 250
            if not page["quotes"] or offset >= page["total"]:
                break
        return found
    try:
        with ThreadPoolExecutor(4) as pool:
            found = {k: v for part in pool.map(load, YAHOO_SECTORS) for k, v in part.items()}
    except Exception as exc:  # the library raises many types; sectors are helpful, not essential
        log.warning("Sector lookup failed: %s", type(exc).__name__)
        return False
    if len(found) < 1000:
        return False
    db.cache_put("sectors_yahoo", found)
    return True


def learn_sectors(found: dict[str, str]) -> None:
    """Remember sectors read from company accounts, for firms NSE leaves unclassified."""
    if found:
        found = {k: YAHOO_SECTORS.get(v, v) for k, v in found.items()}
        db.cache_put("sectors_learned", {**(db.cache_get("sectors_learned", 400 * 86400) or {}), **found})


def around(segment: str, symbol: str, count: int = 30) -> list[dict]:
    """One instrument with its nearest neighbours by rank. Signals compare stocks
    with each other, so a single one cannot be judged alone."""
    found = members(segment)
    at = next((i for i, r in enumerate(found) if r["symbol"] == symbol), None)
    if at is None:
        raise ValueError("That is not in this section")
    first = max(0, min(at - count // 2, len(found) - count))
    return found[first:first + count]


# ---------- Fetch Market ----------

def _census() -> dict[str, dict[str, str]]:
    return {s: {r["symbol"]: r["name"] for r in members(s)} for s in SEGMENTS}


def refresh(progress=None) -> dict:
    """Download every list again and report what joined or left since last time."""
    old = db.cache_get("census", 3650 * 86400) or {"at": time.time(), "sections": _census()}
    db.refresh_from = time.time()
    stale.clear()
    classify(1)
    now = {}
    for n, s in enumerate(SEGMENTS):
        now[s] = {r["symbol"]: r["name"] for r in members(s)}
        if progress:
            progress(n + 1, len(SEGMENTS))
    db.cache_put("census", {"at": time.time(), "sections": now})

    def all_stocks(c):
        return {k: v for s in SIZE for k, v in c.get(s, {}).items()}
    pairs = [("all", "All NSE stocks", all_stocks(old["sections"]), all_stocks(now))]
    pairs += [(s, label, old["sections"].get(s, {}), now[s]) for s, label in SEGMENTS.items()]
    return {"at": time.time(), "since": old["at"], "day": latest_bhav()["day"], "failed": len(stale), "sections": [
        {"key": k, "label": label, "before": len(a), "now": len(b), "added": [{"symbol": s, "name": b[s]} for s in b if s not in a],
         "left": [{"symbol": s, "name": a[s]} for s in a if s not in b]} for k, label, a, b in pairs]}


def _pick(row: dict) -> dict:
    return {k: row[k] for k in ("series", "close", "prev", "turnover", "delivery")}


def _etf_group(text: str) -> str:
    t = text.upper()
    for group, words in {
        "Gold": ("GOLD",), "Silver": ("SILVER",), "Liquid": ("LIQUID", "1D RATE", "OVERNIGHT"),
        "Debt": ("GILT", "BOND", "G-SEC", "GSEC", "SDL", "10 YR", "10YR", "5YR"),
        "Overseas": ("NASDAQ", "S&P 500", "HANG SENG", "NYSE", "FANG"), "Banks": ("BANK",), "IT": (" IT", "NIFTYIT", "TECH"),
        "Healthcare": ("HEALTH", "PHARMA"), "Defence": ("DEFENCE",), "Automobile": ("AUTO", "EV "),
    }.items():
        if any(w in t for w in words):
            return group
    return "Broad and thematic"


def bond_name(symbol: str, series: str) -> str:
    m = re.match(r"^(\d{3,4})GS(\d{4})", symbol)
    if m:
        return f"Government of India {int(m[1]) / 100:.2f}% {m[2]}"
    m = re.match(r"^SGB([A-Z]{1,3})(\d{2})", symbol)
    if m:
        return f"Sovereign Gold Bond, matures 20{m[2]}"
    return symbol


def bond_history(sessions: int = 90) -> dict[str, list]:
    """Daily bars for listed bonds, assembled from NSE end-of-day files."""
    end = date.fromisoformat(latest_bhav()["day"])
    days, day = [], end
    while len(days) < sessions:
        days.append(day)
        day = clock.previous_weekday(day)

    def load(d: date):
        key = f"bonds:{d}"
        found = db.cache_get(key, 400 * 86400)
        if found is None:
            rows = _bhav(d)
            found = [] if rows is None else [
                [r["SYMBOL"], *(_row(r)[k] for k in ("open", "high", "low", "close", "volume"))]
                for r in rows if r["SERIES"] in BOND_SERIES]
            db.cache_put(key, found)
        return d, found

    history: dict[str, list] = {}
    with ThreadPoolExecutor(6) as pool:
        for d, rows in sorted(pool.map(load, days)):
            for symbol, *bar in rows:
                history.setdefault(symbol, []).append([d.toordinal(), *bar])
    return history


def pick(segment: str, count: int, sector: str = "") -> tuple[list[dict], int]:
    """The top `count` of a section, optionally in one sector, and how many exist."""
    found = members(segment)
    if sector:
        found = [r for r in found if r["sector"] == sector]
    return found[:count], len(found)

"""Builds skymoney/data/past.bin.xz: which companies were large, mid and small in
each past half-year since 2008, and prices of those that have since left the exchange.

AMFI's size lists start in 2018. Before that, companies are ranked by the median
value traded each day over the previous six months. The file also carries NSE's own
prices from before 2021 where Yahoo's history is missing or plainly wrong.

Run it in early January and early July, when AMFI publishes a new size list:

    D:/ai-env/Scripts/python.exe tools/build_history.py

Needs openpyxl, which the app itself does not. Downloads about 600 MB once.
"""

from __future__ import annotations

import csv
import gzip
import html
import io
import json
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

import numpy as np
import openpyxl
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skymoney.data import past  # noqa: E402
from skymoney.data import prices as app_prices  # noqa: E402
from skymoney.net import NetError, get  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "skymoney" / "data" / "past.bin.xz"
FIRST = date(2017, 12, 31)  # AMFI's oldest half-year
SWITCH = date(2021, 1, 8)  # NSE's older file format is read before this day
DEEP = 750  # the backtest never looks further down a list
AMFI = "https://www.amfiindia.com/otherdata/categorisation-of-stocks"
CACHE = Path(__file__).resolve().parents[1] / "build" / "nse_days"  # so a stopped run can carry on
OLD = CACHE.parent / "nse_old"
FUND = re.compile(r"BEES$|ETF|^GOLDSHARE$|^KOTAKGOLD$|^LIQUID|^RELGOLD$|^QGOLDHALF$|^SBIGETS$|^JUNIOR")  # files before mid-2011 have no ISIN
NSE = "https://nsearchives.nseindia.com"
SYMBOL = re.compile(r"^[A-Z0-9&_-]{1,30}$")


def period_end(url: str) -> date | None:
    """'...30June2022.xlsx', '...31Dec2023', 'Jul - Dec 2021' and similar."""
    m = re.search(r"(jun|dec)[a-z]*[\s_-]*(20\d\d)", unquote(url).rsplit("/", 1)[-1].lower())
    return m and (date(int(m[2]), 6, 30) if m[1] == "jun" else date(int(m[2]), 12, 31))


def size_lists() -> dict[date, bytes]:
    page = html.unescape(get(AMFI).decode("utf-8", "replace"))
    urls = {d: u for u in re.findall(r"https://[a-z.]*amfiindia\.com/[^\"\\<>]*?\.xlsx", page) if (d := period_end(u)) and d >= FIRST}
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(sorted(urls), pool.map(lambda d: get(urls[d], timeout=60), sorted(urls))))


def read_list(raw: bytes) -> list[tuple[str, str]]:
    """(symbol, isin) of NSE companies, largest first. Trust units are left out."""
    rows = []
    for r in openpyxl.load_workbook(io.BytesIO(raw), read_only=True).worksheets[0].iter_rows(min_row=3, values_only=True):
        value = [x for x in (r[4], r[6]) if isinstance(x, (int, float))]
        symbol, isin = str(r[5] or "").strip().upper(), str(r[2] or "").strip()
        if value and SYMBOL.match(symbol) and symbol != "-" and isin.startswith("IN") and isin[7:9] == "01":
            rows.append((sum(value) / len(value), symbol, isin))
    return [(s, i) for _, s, i in sorted(rows, reverse=True)]


class Names:
    """Follows a company through symbol changes to the symbol it trades under now."""

    def __init__(self):
        listed = [{k.strip(): (v or "").strip() for k, v in r.items()} for r in
                  csv.DictReader(io.StringIO(get(f"{NSE}/content/equities/EQUITY_L.csv").decode("utf-8-sig")))]
        self.now, self.changes = {r["SYMBOL"] for r in listed}, {}
        # The first nine characters name the company and stay the same after a split.
        self.by_isin = {r["ISIN NUMBER"][:9]: r["SYMBOL"] for r in listed if not r["ISIN NUMBER"].startswith("IN9")}
        for r in csv.reader(io.StringIO(get(f"{NSE}/content/equities/symbolchange.csv").decode("latin1"))):
            try:
                self.changes.setdefault(r[1].strip(), []).append((datetime.strptime(r[3].strip().title(), "%d-%b-%Y").date(), r[2].strip()))
            except (ValueError, IndexError):
                continue

    def today(self, symbol: str, day: date, isin: str = "") -> str:
        if isin[:9] in self.by_isin:
            return self.by_isin[isin[:9]]
        for _ in range(8):
            later = [x for x in self.changes.get(symbol, []) if x[0] > day]
            if not later:
                break
            day, symbol = min(later)
        return symbol


def day_rows(day: date, names: Names, gone: set[str]) -> dict[str, list[float]] | None:
    saved = CACHE / f"{day}.gz"
    if saved.exists():
        raw = gzip.decompress(saved.read_bytes())
    else:
        try:
            raw = get(f"{NSE}/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv", timeout=60, retries=4)
        except NetError as exc:
            if exc.status not in (403, 404):
                raise
            raw = b""  # holiday
        if raw or day < date.today() - timedelta(days=7):
            saved.write_bytes(gzip.compress(raw))
    if not raw:
        return None
    if raw[:2] == b"PK":  # NSE has published the odd day as an Excel file named .csv
        rows = [["" if x is None else str(x) for x in r] for r in openpyxl.load_workbook(io.BytesIO(raw), read_only=True).worksheets[0].iter_rows(values_only=True)]
    else:
        rows = list(csv.reader(raw.decode("utf-8", "replace").splitlines(), skipinitialspace=True))
    if not rows or not rows[0] or rows[0][0].strip() != "SYMBOL":
        raise SystemExit(f"NSE's file for {day} is not a price list")
    try:
        if datetime.strptime(rows[1][2].strip(), "%d-%b-%Y").date() != day:
            return None  # a holiday: NSE published the day before under this name
    except (ValueError, IndexError):
        pass  # the odd Excel file writes dates differently
    out = {}
    for r in rows:
        if len(r) > 10 and r[1].strip() in ("EQ", "BE", "BZ"):
            s = names.today(r[0].strip(), day)
            if s in gone:
                out[s] = [float(r[k]) for k in (4, 5, 6, 8, 10)]  # open high low close volume
    return out


@lru_cache(None)
def notices(day: date) -> dict[str, str]:
    """Bonus, split and demerger notices with this ex-date, by symbol."""
    saved = CACHE.parent / "nse_notices" / f"{day}.json"
    if saved.exists():
        return json.loads(saved.read_text("utf-8"))
    found = _notices(day)
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps(found), "utf-8")
    return found


def _notices(day: date) -> dict[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(get(f"{NSE}/archives/equities/bhavcopy/pr/PR{day:%d%m%y}.zip", timeout=60))) as z:
            name = next(n for n in z.namelist() if n.lower().startswith("bc"))
            rows = list(csv.reader(z.read(name).decode("utf-8", "replace").splitlines()))
    except (NetError, StopIteration, zipfile.BadZipFile):
        return {}
    return {r[1].strip(): r[9].strip() for r in rows if len(r) > 9 and r[6].strip() == f"{day:%d/%m/%Y}" and re.search("BONUS|SPL|DEMERG", r[9])}


VERBOSE = False
SIMPLE = sorted({a / b for b in range(2, 21) for a in (1, 2, 3, 4) if a < b and b <= (20 if a == 1 else 5)})


def adjust(rows: list[tuple[int, list[float]]], symbol: str) -> list[list[float]]:
    """Scale older prices for splits, bonuses and demergers. Daily limits rule out
    a real overnight fall of 28% for most stocks, so a larger one is such an event.
    Smaller gaps count only if NSE gave notice. Below 2 rupees, ticks look like gaps."""
    factor, out = 1.0, []
    for n in range(len(rows) - 1, -1, -1):
        day, (o, h, lo, c, v) = rows[n]
        out.append([day, *(round(x * factor, 4) for x in (o, h, lo, c)), round(v / factor)])
        before = rows[n - 1][1][3] if n else 0
        gap = o / before if before >= 2 else 1
        if before >= 2 and rows[n][1][3] / before > 2:  # consolidation, or relisted after insolvency
            factor *= rows[n][1][3] / before
        elif gap < 0.72 or (gap < 0.9 and symbol in notices(date.fromordinal(day))):
            near = min(SIMPLE, key=lambda x: abs(x / gap - 1))
            used = near if abs(near / gap - 1) < 0.06 else gap
            print(f"  {symbol} {date.fromordinal(day)}: opened at {gap:.3f} of the last close, adjusted by {used:.3f}") if VERBOSE else None
            factor *= used
    return out[::-1]


def old_file(day: date) -> bytes:
    saved = OLD / f"{day}.zip"
    if not saved.exists():
        try:
            raw = get(f"{NSE}/content/historical/EQUITIES/{day.year}/{f'{day:%b}'.upper()}/cm{f'{day:%d%b%Y}'.upper()}bhav.csv.zip", timeout=60, retries=4)
        except NetError as exc:
            if exc.status not in (403, 404):
                raise
            raw = b""  # holiday
        saved.write_bytes(raw)
    return saved.read_bytes()


class OldDays:
    """Every NSE daily file from 2007 to the switch, as compact columns."""

    def __init__(self, names: Names):
        OLD.mkdir(parents=True, exist_ok=True)
        first = date(2007, 1, 1)
        days = [d for n in range((SWITCH - first).days) if (d := first + timedelta(n)).weekday() < 5]
        self.ids, place, isins, memo, when, who, what = [], {}, {}, {}, [], [], []
        with ThreadPoolExecutor(6) as pool:
            for day, raw in zip(days, pool.map(old_file, days)):
                if not raw:
                    continue
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    lines = z.read(z.namelist()[0]).decode("latin1").splitlines()
                value, name = [], []
                for r in csv.reader(lines[1:]):
                    if len(r) < 11 or r[1].strip() not in ("EQ", "BE", "BZ"):
                        continue
                    symbol, isin = r[0].strip(), r[12].strip() if len(r) > 12 else ""
                    key = (symbol, isin, day if symbol in names.changes else 0)
                    if key not in memo:
                        memo[key] = names.today(symbol, day, isin)
                    s = memo[key]
                    if isin:
                        isins[s] = isin
                    if s not in place:
                        place[s] = len(self.ids)
                        self.ids.append(s)
                    name.append(place[s])
                    value.append([float(r[k]) for k in (2, 3, 4, 5, 8, 9)])  # open high low close volume value
                when += [day.toordinal()] * len(name)
                who += name
                what.append(np.array(value))
        self.when, self.who, self.what, self.place = np.array(when, np.int32), np.array(who, np.int32), np.concatenate(what), place
        self.share = np.array([(i[7:9] == "01" and i.startswith("IN") and not i.startswith("INF")) if (i := isins.get(s)) else not FUND.search(s) for s in self.ids])

    def busiest(self, start: date) -> list[str]:
        days = np.unique(self.when)
        window = days[days < start.toordinal()][-126:]
        w = (self.when >= window[0]) & (self.when < start.toordinal()) & self.share[self.who]
        t = pd.DataFrame({"s": self.who[w], "d": self.when[w], "v": self.what[w, 5]}).groupby(["s", "d"]).v.sum().unstack("d").reindex(columns=window).fillna(0)
        return [self.ids[i] for i in t.median(axis=1).sort_values(ascending=False).index[:DEEP]]

    def rows(self, symbol: str) -> list[tuple[int, list[float]]]:
        """One bar a day. Where two old symbols became one, follow the price that carries on."""
        if symbol not in self.place:
            return []
        k = np.flatnonzero((self.who == self.place[symbol]) & (self.what[:, :4] > 0).all(axis=1))
        out: list = []
        for i in k:
            bar = (int(self.when[i]), self.what[i, :5].tolist())
            if out and out[-1][0] == bar[0]:
                before = out[-2][1][3] if len(out) > 1 else None
                better = abs(np.log(bar[1][3] / before)) < abs(np.log(out[-1][1][3] / before)) if before else bar[1][4] > out[-1][1][4]
                if better:
                    out[-1] = bar
            else:
                out.append(bar)
        return out


def repairs(old: OldDays, live: list[str]) -> dict[str, list]:
    """NSE's own bars for days before the switch where Yahoo has none, or disagrees
    with NSE. The last bar is also in Yahoo's history, to line the two up."""
    import yfinance as yf
    out, edge = {}, pd.Timestamp(SWITCH)
    for i in range(0, len(live), 40):
        part = live[i:i + 40]
        raw = yf.download([f"{s}.NS" for s in part], start="2006-12-01", end="2021-03-01", interval="1d", auto_adjust=False, actions=False,
                          group_by="ticker", progress=False, threads=6, timeout=30)
        for s in part:
            bars = old.rows(s)
            if len(bars) < 2:
                continue
            nse = pd.Series([b[1][3] for b in bars], index=pd.DatetimeIndex([date.fromordinal(b[0]) for b in bars]))
            f = raw[f"{s}.NS"].rename(columns=str.lower) if f"{s}.NS" in raw.columns.get_level_values(0) else None
            f = app_prices._join_events(app_prices._clean(f)) if f is not None else None
            until = edge
            if f is not None and len(f):
                both = f.index.intersection(nse.index)
                a, b = f["close"][both].pct_change(), nse[both].pct_change()
                gap = (a - b).abs()
                wrong = len(both) <= 60 or (gap > 0.03).mean() > 0.01 or ((a.abs() > 0.25) & (b.abs() < 0.21)).any() or ((a > 0.4) & (gap > 0.15)).any() \
                    or bool(((f["close"] / f["close"].shift() > 2) & (f["close"].shift() >= 2)).any())
                if not wrong:
                    if (nse.index < f.index[0]).sum() <= 5:
                        continue  # Yahoo is complete
                    until = f.index[0]
            kept = [b for b in bars if date.fromordinal(b[0]) <= until.date()]
            if kept:
                out[s] = adjust(kept, s)
        print("checked", min(i + 40, len(live)), "of", len(live), "against Yahoo", flush=True)
    return out


def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    names, lists = Names(), []
    print("Reading NSE's daily files since 2007")
    old = OldDays(names)
    for year in range(2008, 2018):
        for month in (1, 7):
            lists.append({"from": date(year, month, 1).isoformat(), "symbols": old.busiest(date(year, month, 1)), "by": "value traded"})
    for end, raw in size_lists().items():
        start = end + timedelta(days=8)  # AMFI publishes in the first week
        found = read_list(raw)
        if len(found) < 1000:
            raise SystemExit(f"The list for {end} looks wrong: {len(found)} companies")
        # A list can still show a symbol that changed during its half-year.
        lists.append({"from": start.isoformat(), "symbols": list(dict.fromkeys(names.today(s, end - timedelta(days=184), i) for s, i in found))[:DEEP]})
    gaps = [(date.fromisoformat(b["from"]) - date.fromisoformat(a["from"])).days for a, b in zip(lists, lists[1:])]
    if max(gaps) > 192:
        raise SystemExit("A half-year is missing")
    wanted = {s for part in lists for s in part["symbols"]}
    gone = wanted - names.now
    print(len(lists), "half-years,", len(wanted), "companies,", len(gone), "have left the exchange. Reading their prices", flush=True)
    raw = {s: old.rows(s) for s in gone}
    days = [d for n in range((date.today() - SWITCH).days) if (d := SWITCH + timedelta(n)).weekday() < 5]
    with ThreadPoolExecutor(6) as pool:
        for day, rows in zip(days, pool.map(lambda d: day_rows(d, names, gone), days)):
            for s, r in (rows or {}).items():
                raw[s].append((day.toordinal(), r))
    live = sorted({s for part in lists if part["from"] < SWITCH.isoformat() for s in part["symbols"]} & names.now)
    body = {"built": date.today().isoformat(), "lists": lists, "prices": {s: adjust(r, s) for s, r in sorted(raw.items()) if r},
            "repairs": repairs(old, live), "nifty": [[b[0], b[4]] for b in adjust(old.rows("NIFTYBEES"), "NIFTYBEES")]}
    OUT.write_bytes(past.pack(body))
    print("Wrote", OUT, OUT.stat().st_size, "bytes;", len(gone - set(body["prices"])), "without prices;", len(body["repairs"]), "repaired")


if __name__ == "__main__":
    main()

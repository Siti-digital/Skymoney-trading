"""Builds skymoney/data/past.json.gz: which companies were large, mid and small in
each past half-year, and prices of those that have since left the exchange.

Run it in early January and early July, when AMFI publishes a new size list:

    D:/ai-env/Scripts/python.exe tools/build_history.py

Needs openpyxl, which the app itself does not. Downloads about 400 MB once.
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
from pathlib import Path
from urllib.parse import unquote

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skymoney.net import NetError, get  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "skymoney" / "data" / "past.json.gz"
FIRST = date(2020, 12, 31)  # oldest half-year kept
AMFI = "https://www.amfiindia.com/otherdata/categorisation-of-stocks"
CACHE = Path(__file__).resolve().parents[1] / "build" / "nse_days"  # so a stopped run can carry on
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
    out = {}
    for r in rows:
        if len(r) > 10 and r[1].strip() in ("EQ", "BE", "BZ"):
            s = names.today(r[0].strip(), day)
            if s in gone:
                out[s] = [float(r[k]) for k in (4, 5, 6, 8, 10)]  # open high low close volume
    return out


def notices(day: date) -> dict[str, str]:
    """Bonus, split and demerger notices with this ex-date, by symbol."""
    try:
        with zipfile.ZipFile(io.BytesIO(get(f"{NSE}/archives/equities/bhavcopy/pr/PR{day:%d%m%y}.zip", timeout=60))) as z:
            name = next(n for n in z.namelist() if n.lower().startswith("bc"))
            rows = list(csv.reader(z.read(name).decode("utf-8", "replace").splitlines()))
    except (NetError, StopIteration, zipfile.BadZipFile):
        return {}
    return {r[1].strip(): r[9].strip() for r in rows if len(r) > 9 and r[6].strip() == f"{day:%d/%m/%Y}" and re.search("BONUS|SPL|DEMERG", r[9])}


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
        if gap < 0.72 or (gap < 0.9 and symbol in notices(date.fromordinal(day))):
            near = min(SIMPLE, key=lambda x: abs(x / gap - 1))
            used = near if abs(near / gap - 1) < 0.06 else gap
            print(f"  {symbol} {date.fromordinal(day)}: opened at {gap:.3f} of the last close, adjusted by {used:.3f}")
            factor *= used
    return out[::-1]


def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    names, lists, gone = Names(), [], set()
    for end, raw in size_lists().items():
        start = end + timedelta(days=8)  # AMFI publishes in the first week
        found = read_list(raw)
        if len(found) < 1000:
            raise SystemExit(f"The list for {end} looks wrong: {len(found)} companies")
        # A list can still show a symbol that changed during its half-year.
        symbols = list(dict.fromkeys(names.today(s, end - timedelta(days=184), i) for s, i in found))
        gone |= set(symbols) - names.now
        lists.append({"from": start.isoformat(), "symbols": symbols})
        print(start, len(symbols), "companies")
    gaps = [(date.fromisoformat(b["from"]) - date.fromisoformat(a["from"])).days for a, b in zip(lists, lists[1:])]
    if max(gaps) > 190:
        raise SystemExit("A half-year is missing")
    print(len(gone), "have left the exchange. Reading their prices")
    first = date.fromisoformat(lists[0]["from"])
    days = [d for n in range((date.today() - first).days) if (d := first + timedelta(n)).weekday() < 5]
    prices: dict[str, list] = {s: [] for s in gone}
    with ThreadPoolExecutor(6) as pool:
        for n, (day, rows) in enumerate(zip(days, pool.map(lambda d: day_rows(d, names, gone), days))):
            for s, r in (rows or {}).items():
                prices[s].append((day.toordinal(), r))
            if n % 100 == 0:
                print(day, flush=True)
    body = {"built": date.today().isoformat(), "lists": lists, "prices": {s: adjust(r, s) for s, r in sorted(prices.items()) if r}}
    OUT.write_bytes(gzip.compress(json.dumps(body, separators=(",", ":")).encode(), 9, mtime=0))
    print("Wrote", OUT, OUT.stat().st_size, "bytes;", len(gone - set(body["prices"])), "without prices")


if __name__ == "__main__":
    main()

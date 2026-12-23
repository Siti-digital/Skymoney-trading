"""Mutual funds: AMFI prices for the whole industry, mfapi.in for full history."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from .. import clock, db
from ..net import NetError, get


def _parse(raw: bytes) -> list[dict]:
    """AMFI files are section headings followed by ';' rows. Columns are found by
    name because the current and historical files order them differently."""
    out, category, cols = [], "", {}
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if ";" not in line:
            m = re.match(r"^(Open|Close|Interval).*?\((.*)\)\s*$", line)
            if m:
                category = m[2].strip() if m[1] == "Open" else ""
            continue
        parts = [p.strip() for p in line.split(";")]
        if parts[0] == "Scheme Code":
            cols = {re.sub(r"\W", "", p).lower(): i for i, p in enumerate(parts)}
            continue
        if not cols or len(parts) < len(cols) or not parts[0].isdigit():
            continue
        try:
            nav = float(parts[cols["netassetvalue"]])
        except ValueError:
            continue
        isin = parts[next(i for k, i in cols.items() if k.startswith("isindivpayout"))]
        out.append({"code": parts[0], "name": parts[cols["schemename"]], "plan": parts[cols["plan"]], "option": parts[cols["option"]],
                    "isin": isin, "nav": nav, "date": parts[cols["date"]], "category": category})
    return out


def latest() -> list[dict]:
    day = clock.last_close_time().date()
    key = f"amfi:{day}"
    found = db.cache_get(key, db.limit(12 * 3600))
    if found is None:
        found = _parse(get("https://portal.amfiindia.com/spages/NAVAll.txt", timeout=45))
        db.cache_put(key, found)
    return found


def navs_on(day: date) -> dict[str, float]:
    """All fund prices on a past date, stepping back over holidays."""
    for _ in range(6):
        key = f"amfi_hist:{day}"
        found = db.cache_get(key, 3650 * 86400)
        if found is None:
            raw = get(f"https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt={day:%d-%b-%Y}&todt={day:%d-%b-%Y}", timeout=60)
            found = {r["code"]: r["nav"] for r in _parse(raw)}
            if found:
                db.cache_put(key, found)
        if len(found) > 1000:
            return found
        day = clock.previous_weekday(day)
    return {}


def _is_direct_growth(r: dict) -> bool:
    text = f"{r['name']} {r['plan']} {r['option']}".lower()
    return "direct" in text and "growth" in text and not any(w in text for w in ("idcw", "dividend", "bonus", "segregated"))


def _short(category: str) -> str:
    return re.sub(r"^.*? - ", "", category).replace("’", "'")


def members() -> list[dict]:
    """Direct-growth funds ranked on returns against their own category, so a
    good debt fund is not buried under every equity fund after a bull run."""
    today = clock.last_close_time().date()

    def build():
        with ThreadPoolExecutor(4) as pool:
            past = dict(zip(("m6", "y1", "y3"), pool.map(navs_on, (
                today - timedelta(days=182), today - timedelta(days=365), today - timedelta(days=1096)))))
        fresh = today - timedelta(days=10)
        found = []
        for r in latest():
            if not r["category"] or not _is_direct_growth(r) or r["nav"] <= 0:
                continue
            if any(w in r["category"] for w in ("ETF", "Exchange Traded", "Fixed Term")):
                continue
            try:
                if datetime.strptime(r["date"], "%d-%b-%Y").date() < fresh:
                    continue
            except ValueError:
                continue
            row = {"symbol": f"MF{r['code']}", "name": r["name"], "sector": _short(r["category"]), "isin": r["isin"], "kind": "mf",
                   "series": "MF", "close": r["nav"], "turnover": 0.0, "delivery": 0.0}
            for key, years in (("m6", 0.5), ("y1", 1), ("y3", 3)):
                old = past[key].get(r["code"], 0)
                row[key] = (r["nav"] / old) ** (1 / max(years, 1)) - 1 if old > 0 else None
            if row["y1"] is not None:
                found.append(row)
        groups: dict[str, list] = {}
        for row in found:
            groups.setdefault(row["sector"], []).append(row)
        for group in groups.values():
            for key in ("m6", "y1", "y3"):
                ranked = sorted((r for r in group if r[key] is not None), key=lambda r: r[key])
                for i, r in enumerate(ranked):
                    r.setdefault("ranks", {})[key] = (i + 0.5) / len(ranked)
            for r in group:
                k = r.pop("ranks")
                # No 3-year record means no credit for one.
                r["rank_score"] = 0.5 * k.get("y3", 0.25) + 0.35 * k["y1"] + 0.15 * k.get("m6", 0.5)
        return sorted(found, key=lambda r: -r["rank_score"])

    key = f"mf_members:{today}"
    found = db.cache_get(key, db.limit(12 * 3600))
    if found is None:
        found = build()
        db.cache_put(key, found)
    return found


def history(code: str) -> list:
    """[[ordinal day, nav], ...] oldest first."""
    if not code.isdigit():
        raise ValueError("Bad fund code")
    key = f"mf_hist:{code}"
    found = db.cache_get(key, 20 * 3600)
    if found is None:
        body = json.loads(get(f"https://api.mfapi.in/mf/{code}"))
        found = sorted([datetime.strptime(p["date"], "%d-%m-%Y").toordinal(), float(p["nav"])]
                       for p in body.get("data", []) if float(p["nav"]) > 0)
        db.cache_put(key, found)
    return found


def histories(codes: list[str], progress=None) -> dict[str, list]:
    out = {}

    def load(code):
        try:
            return code, history(code)
        except (NetError, ValueError, KeyError):
            return code, []
    with ThreadPoolExecutor(6) as pool:
        for i, (code, rows) in enumerate(pool.map(load, codes)):
            out[code] = rows
            if progress:
                progress(i + 1, len(codes))
    return out


def nav_by_isin() -> dict[str, float]:
    return {r["isin"]: r["nav"] for r in latest() if r["isin"].startswith("IN")}

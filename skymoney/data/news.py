"""Recent news for one share and for the whole market, with a plain word-count tone.

Sources: Upstox news when its free token is saved, company filings to NSE, and
free headline feeds of Indian financial papers. No paid key is needed.
Headlines are written by strangers: they are data, shown as text, never followed.
"""

from __future__ import annotations

import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime

from .. import clock, db
from ..net import NetError, get
from . import feeds

log = logging.getLogger("skymoney")
PAPERS = {
    "Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Economic Times stocks": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Mint": "https://www.livemint.com/rss/markets",
    "Mint companies": "https://www.livemint.com/rss/companies",
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
    "BusinessLine": "https://www.thehindubusinessline.com/markets/feeder/default.rss",
}
FILINGS = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
WEEK = 7 * 86400

# How strongly a word leans, and which way. Whole words or phrases only.
GOOD = {
    2.0: "order win|wins order|bags order|secures order|record profit|profit jumps|profit surges|profit soars|profit doubles|net profit rises|upgrade|upgraded|upgrades|buyback|bonus issue|debt free|usfda approval|gets approval|beats estimates|raises guidance|multibagger|turnaround",
    1.0: "surge|surges|surged|jump|jumps|jumped|soar|soars|soared|rally|rallies|rallied|gain|gains|gained|rise|rises|rose|record high|52-week high|all-time high|outperform|overweight|buy rating|target raised|raises target|strong|growth|expands|expansion|wins|bags|secures|approval|approved|dividend|profit up|recovers|rebounds|acquires|partnership|contract",
}
BAD = {
    2.0: "fraud|scam|default|defaults|insolvency|bankruptcy|sebi order|sebi bars|raid|raids|probe|investigation|forensic audit|auditor resigns|resignation of auditor|net loss|loss widens|profit falls|profit drops|profit slumps|profit plunges|downgrade|downgraded|downgrades|pledge|misses estimates|cuts guidance|usfda warning|warning letter|import alert|show cause|penalty",
    1.0: "fall|falls|fell|drop|drops|dropped|slump|slumps|slumped|plunge|plunges|plunged|crash|crashes|tumble|tumbles|tumbled|sinks|slides|slips|decline|declines|declined|weak|loss|losses|lawsuit|fine|fined|strike|fire breaks out|plant fire|shutdown|52-week low|underperform|underweight|sell rating|target cut|cuts target|resigns|resignation|delay|delayed|concern|concerns|warns|selloff|sell-off|outflow",
}
_words = [(re.compile(rf"(?<![\w-])(?:{text})(?![\w-])", re.I), sign * weight) for sign, book in ((1, GOOD), (-1, BAD)) for weight, text in book.items()]
# Round-ups name many companies at once, so their words say nothing about any one of them.
ROUNDUP = re.compile(r"nifty|sensex|market wrap|weekly wrap|stocks? (?:to|picks?|in focus)|top (?:gainers|losers|stock)|gainers and losers|stock market|opening bell|closing bell|\b\d+ (?:nifty|stocks|other)|check list|others\b", re.I)
FLIP = re.compile(r"\b(?:no|not|denies|denied|without|despite|unlikely)\b", re.I)


def tone(title: str, company: bool = False) -> float:
    """-1 (bad) to +1 (good) for one headline. Strong phrases count double."""
    if company and ROUNDUP.search(title):
        return 0.0
    total = sum(weight * len(found.findall(title)) for found, weight in _words)
    if FLIP.search(title):
        total *= 0.3
    return round(math.tanh(total / 2), 2)


def _items(raw: bytes, source: str) -> list[dict]:
    """Headlines from one RSS file. The parser refuses entities, so a hostile file cannot expand."""
    from defusedxml import ElementTree
    out = []
    for x in ElementTree.fromstring(raw).iter("item"):
        title, when = " ".join((x.findtext("title") or "").split()), (x.findtext("pubDate") or "").strip()
        try:
            at = parsedate_to_datetime(when)
        except (TypeError, ValueError):
            try:
                at = datetime.strptime(when, "%d-%b-%Y %H:%M:%S")
            except ValueError:
                continue
        at = (at if at.tzinfo else at.replace(tzinfo=clock.IST)).timestamp()
        if title:
            if source == "NSE filing" and "mutual fund" in f"{title} {x.findtext('description')}".lower():
                continue  # hundreds a day, and they borrow the names of listed companies
            out.append({"title": title[:220], "at": at, "source": source, "more": " ".join(re.sub(r"<[^>]+>", " ", x.findtext("description") or "").split())[:300]})
    return out


def _papers() -> list[dict]:
    """All market headlines of the past week, newest first. Read again every 10 minutes."""
    found = db.cache_get("news_papers", 600)
    if found is None:
        def load(pair):
            try:
                return _items(get(pair[1], timeout=12, retries=0), pair[0])
            except (NetError, ValueError, SyntaxError) as exc:
                log.warning("%s headlines failed: %s", pair[0], type(exc).__name__)
                return []
        with ThreadPoolExecutor(6) as pool:
            rows = [r for part in pool.map(load, [*PAPERS.items(), ("NSE filing", FILINGS)]) for r in part]
        old = db.cache_get("news_papers", WEEK) or []  # feeds only hold a day or so: keep what was read before
        seen, found = set(), []
        for r in sorted(rows + old, key=lambda r: -r["at"]):
            if time.time() - r["at"] < WEEK and (r["title"], r["more"][:60]) not in seen:
                seen.add((r["title"], r["more"][:60]))
                found.append(r)
        found = found[:4000]
        if rows:
            db.cache_put("news_papers", found)
    return found


SUFFIX = re.compile(r"\b(limited|ltd\.?|corporation|corp\.?|company|co\.?|india|industries|enterprises|the|and|&|of|\(.*?\))\b|[().,]", re.I)


def _about(name: str, symbol: str) -> re.Pattern | None:
    """A pattern for this company in a headline: its name without the legal endings."""
    core = " ".join(SUFFIX.sub(" ", name).split())
    parts = [re.escape(core)] if len(core) >= 5 or " " in core else []
    full = " ".join(re.sub(r"\b(limited|ltd\.?)\b", "", name, flags=re.I).split())
    if len(full) >= 4:
        parts.append(re.escape(full))
    if len(symbol) >= 4 and symbol.isalpha():
        parts.append(re.escape(symbol))
    return re.compile(rf"(?<!\w)(?:{'|'.join(dict.fromkeys(parts))})(?!\w)", re.I) if parts else None


def _upstox(items: list[dict]) -> dict[str, list[dict]]:
    """Upstox's own news for up to 30 shares in one request."""
    feed = feeds.FEEDS["upstox"]
    if feed.ready():
        return {}
    keys = {k: i["symbol"] for i in items if (k := feed.key(i))}
    out, names = {}, list(keys)
    for n in range(0, len(names), 30):
        data = feed._get("/v2/news", {"category": "instrument_keys", "instrument_keys": ",".join(names[n:n + 30]), "page_size": 100})
        for key, rows in data.items():
            if key in keys:
                out[keys[key]] = [{"title": str(r.get("heading", ""))[:220], "at": float(r.get("published_time") or 0) / 1000, "source": "Upstox", "more": str(r.get("summary", ""))[:300]} for r in rows if r.get("heading")]
    return out


def for_many(items: list[dict]) -> dict[str, list[dict]]:
    """Headlines of the past week by symbol, newest first."""
    items = [i for i in items if i["kind"] == "equity"]
    try:
        direct = _upstox(items)
    except (NetError, ValueError, TypeError) as exc:
        log.warning("Upstox news failed: %s", type(exc).__name__)
        direct = {}
    papers, out = _papers(), {}
    text = [f"{r['title']} {r['more'] if r['source'] == 'NSE filing' else ''}" for r in papers]
    for i in items:
        found, about = list(direct.get(i["symbol"], [])), _about(i["name"], i["symbol"])
        if about:
            found += [r for r, t in zip(papers, text) if about.search(t)]
        seen, keep = set(), []
        for r in sorted(found, key=lambda r: -r["at"]):
            short = r["title"].lower()[:70]
            if short not in seen:
                seen.add(short)
                # A filing's title is only the company's name. What it says is in the text.
                title = f"{r['title']}: {r['more']}" if r["source"] == "NSE filing" and r["more"] else r["title"]
                keep.append({"title": title[:220], "source": r["source"], "at": r["at"], "date": datetime.fromtimestamp(r["at"], clock.IST).date().isoformat(), "tone": tone(title, True)})
        if keep:
            out[i["symbol"]] = keep[:12]
    return out


def lean(rows: list[dict]) -> dict:
    """One number for a list of headlines. Newer ones count more: half after two days."""
    now, total, weight = time.time(), 0.0, 0.0
    for r in rows:
        w = 0.5 ** (max(0.0, now - r["at"]) / (2 * 86400))
        total, weight = total + w * r["tone"], weight + w
    if weight < 0.05:
        return {"score": 0.0, "word": "None", "count": len(rows)}
    score = total / (weight + 1)  # one lone headline is weak evidence
    return {"score": round(score, 2), "word": "Good" if score > 0.12 else "Bad" if score < -0.12 else "Mixed", "count": len(rows)}


def market() -> dict:
    """The mood of the market pages, and the newest headlines."""
    rows = [{**r, "tone": tone(r["title"])} for r in _papers() if r["source"] != "NSE filing"]
    fresh = [r for r in rows if time.time() - r["at"] < 2 * 86400]
    return {**lean(fresh), "rows": [{k: r[k] for k in ("title", "source", "at", "tone")} for r in fresh[:25]]}

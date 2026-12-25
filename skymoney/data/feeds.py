"""Live prices from Upstox, Zerodha Kite or free delayed public data.

Every feed returns {symbol: Quote}. `ts` is when the price traded, not when we
asked, so stale data can be recognised everywhere downstream.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime

from .. import clock, config, db, vault
from ..net import NetError, get

log = logging.getLogger("skymoney")


@dataclass
class Quote:
    price: float
    prev_close: float
    ts: float
    volume: float = 0.0
    bids: list = field(default_factory=list)  # [[price, qty], ...] best first
    asks: list = field(default_factory=list)
    upper: float = 0.0  # circuit limits
    lower: float = 0.0
    open: float = 0.0  # today's first, highest and lowest price
    high: float = 0.0
    low: float = 0.0

    def dict(self) -> dict:
        return asdict(self) | {"age": max(0.0, time.time() - self.ts)}


def _day(q: dict) -> tuple[float, float, float]:
    """Today's open, high and low."""
    found = q.get("ohlc") or {}
    return tuple(float(found.get(k) or 0) for k in ("open", "high", "low"))


def _stamp(value) -> float:
    """Feeds send epoch milliseconds, ISO text or 'YYYY-MM-DD HH:MM:SS' in IST."""
    if value in (None, "", 0, "0"):
        return 0.0
    text = str(value)
    if text.isdigit():
        n = int(text)
        return n / 1000 if n > 10**11 else float(n)
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    return (t if t.tzinfo else t.replace(tzinfo=clock.IST)).timestamp()


def _levels(rows) -> list:
    return [[float(r["price"]), float(r["quantity"])] for r in rows or [] if r.get("price") and r.get("quantity")]


class PublicFeed:
    name, short = "public", "Public"
    label = "Public (15 min delayed)"
    realtime = False

    def ready(self) -> str:
        return ""

    def quotes(self, items: list[dict]) -> dict[str, Quote]:
        import yfinance as yf

        from .prices import ticker
        usable = [i for i in items if i.get("kind") not in ("bond", "mf")]
        if not usable:
            return {}
        names = [ticker(i["symbol"]) for i in usable]
        raw = yf.download(names, period="5d", interval="5m" if len(names) > 40 else "1m", auto_adjust=False, group_by="ticker",
                          progress=False, threads=8, timeout=15)
        out = {}
        for item, name in zip(usable, names):
            try:
                f = raw[name].dropna(subset=["Close"])
            except KeyError:
                continue
            if f.empty:
                continue
            days = f.index.tz_convert(clock.IST).date
            today = f[days == days[-1]]
            before = f[days < days[-1]]
            last = float(today["Close"].iloc[-1])
            out[item["symbol"]] = Quote(last, float(before["Close"].iloc[-1]) if len(before) else last,
                                        today.index[-1].timestamp(), float(today["Volume"].sum()),
                                        open=float(today["Open"].iloc[0]), high=float(today["High"].max()), low=float(today["Low"].min()))
        return out


class UpstoxFeed:
    name, short = "upstox", "Upstox"
    label = "Upstox live"
    realtime = True
    _calls: deque = deque(maxlen=2000)  # when each recent request was made

    def room(self) -> int:
        """Requests left out of the 2,000 Upstox allows in any 30 minutes."""
        since = time.time() - 1800
        return 2000 - sum(1 for t in list(self._calls) if t > since)

    def ready(self) -> str:
        token = vault.get("upstox_token")
        if not token:
            return "Paste your Upstox Analytics Token in Settings."
        expiry = token_expiry(token)
        if expiry and expiry < time.time():
            return "Your Upstox token has expired. Generate a new one."
        return ""

    def _get(self, path: str, params=None) -> dict:
        token = vault.get("upstox_token")
        if not token:
            raise NetError("Upstox is not connected")
        self._calls.append(time.time())
        try:
            raw = get(f"https://api.upstox.com{path}", params=params,
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        except NetError as exc:
            if exc.status == 401:
                raise NetError("Upstox rejected the token. Generate a new one in Settings.", 401) from None
            raise
        return json.loads(raw).get("data") or {}

    def key(self, item: dict) -> str | None:
        if item.get("kind") == "index":
            return item.get("upstox")
        if item.get("isin", "").startswith("IN"):
            return f"NSE_EQ|{item['isin']}"
        return upstox_keys().get(item["symbol"])

    def quotes(self, items: list[dict]) -> dict[str, Quote]:
        keys = {k: i["symbol"] for i in items if (k := self.key(i))}
        out, names = {}, list(keys)
        for n in range(0, len(names), 500):
            data = self._get("/v3/market-quote/quotes", {"instrument_key": ",".join(names[n:n + 500])})
            for q in data.values():
                symbol = keys.get(q.get("instrument_token"))
                price = float(q.get("last_price") or 0)
                if not symbol or price <= 0:
                    continue
                depth = q.get("depth") or {}
                prev = float(q.get("prev_close_price") or 0) or price - float(q.get("net_change") or 0)
                out[symbol] = Quote(price, prev, _stamp(q.get("last_trade_time")) or _stamp(q.get("timestamp")),
                                    float(q.get("volume") or 0), _levels(depth.get("buy")), _levels(depth.get("sell")),
                                    float(q.get("upper_circuit_limit") or 0), float(q.get("lower_circuit_limit") or 0), *_day(q))
        return out


class KiteFeed:
    name, short = "kite", "Kite"
    label = "Zerodha Kite live"
    realtime = True

    def ready(self) -> str:
        from ..broker import kite
        if not kite.has_keys("connect"):
            return "Save your Kite Connect app's key and secret in Settings first."
        if not kite.connected("connect"):
            return "You are not signed in to your Kite Connect app today."
        return ""

    def quotes(self, items: list[dict]) -> dict[str, Quote]:
        from ..broker import kite
        keys = {(i["kite"] if i.get("kind") == "index" else f"NSE:{kite.trading_symbol(i)}"): i["symbol"] for i in items}
        out, names = {}, list(keys)
        for n in range(0, len(names), 500):
            if n:
                time.sleep(1.05)  # documented limit: one quote call a second
            for key, q in kite.quote(names[n:n + 500]).items():
                price = float(q.get("last_price") or 0)
                if price <= 0 or key not in keys:
                    continue
                depth = q.get("depth") or {}
                out[keys[key]] = Quote(price, float((q.get("ohlc") or {}).get("close") or price),
                                       _stamp(q.get("last_trade_time")) or _stamp(q.get("timestamp")), float(q.get("volume") or 0),
                                       _levels(depth.get("buy")), _levels(depth.get("sell")),
                                       float(q.get("upper_circuit_limit") or 0), float(q.get("lower_circuit_limit") or 0), *_day(q))
        return out


FEEDS = {f.name: f for f in (PublicFeed(), UpstoxFeed(), KiteFeed())}
_quotes: dict[str, Quote] = {}
_asked: dict[str, float] = {}
_lock = threading.Lock()
last_error = ""
_kite_down = (0.0, "")  # retry Kite after this time, and why it failed
RETRY = 60.0


def standby() -> str:
    """Why Upstox is standing in for Zerodha prices, or "" if it is not. Both are
    live, and the screen always names the one in use."""
    if config.get("feed") != "kite":
        return ""
    reason = FEEDS["kite"].ready() or (_kite_down[1] if time.time() < _kite_down[0] else "")
    return reason if reason and not FEEDS["upstox"].ready() else ""


def active():
    return FEEDS["upstox"] if standby() else FEEDS[config.get("feed")]


def reset() -> None:
    global _kite_down
    _kite_down = (0.0, "")
    with _lock:
        _quotes.clear()
        _asked.clear()


def quotes(items: list[dict], max_age: float | None = None) -> dict[str, Quote]:
    """Prices from the selected feed, reusing any fetched within `max_age` seconds.
    If Zerodha fails, Upstox takes over when it is connected, and the screen says
    so. Otherwise we return nothing: silently swapping in delayed prices under a
    "live" label would be dangerous."""
    global last_error, _kite_down
    feed = active()
    max_age = max_age if max_age is not None else (2.0 if feed.realtime else 60.0)
    now = time.time()
    with _lock:
        need = [i for i in items if now - _asked.get(i["symbol"], 0) > max_age]
    if need:
        try:
            try:
                got = feed.quotes(need)
            except Exception as exc:
                if feed.name != "kite" or FEEDS["upstox"].ready():
                    raise
                log.warning("Kite prices failed, using Upstox: %s", type(exc).__name__)
                reset()
                _kite_down = (now + RETRY, str(exc) if isinstance(exc, NetError) else "Zerodha did not return prices")
                feed, need = FEEDS["upstox"], items
                got = feed.quotes(need)
            last_error = ""
        except Exception as exc:
            log.warning("Quote fetch failed: %s", type(exc).__name__)
            last_error = str(exc) if isinstance(exc, NetError) else f"{feed.label} did not return prices"
            got = {}
        with _lock:
            for i in need:
                _asked[i["symbol"]] = now
                if i["symbol"] in got:
                    _quotes[i["symbol"]] = got[i["symbol"]]
                elif last_error:
                    _quotes.pop(i["symbol"], None)
    with _lock:
        return {i["symbol"]: _quotes[i["symbol"]] for i in items if i["symbol"] in _quotes}


def token_expiry(token: str) -> float:
    """Expiry time inside an Upstox token (a JWT). Display only, never trusted."""
    try:
        part = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("exp", 0))
    except (IndexError, ValueError, AttributeError, TypeError):
        return 0.0


def upstox_keys() -> dict[str, str]:
    """Trading symbol to Upstox key, needed for bonds whose ISIN NSE files omit."""
    found = db.cache_get("upstox_keys", 72 * 3600)
    if found is None:
        import gzip
        import io
        raw = get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=60)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as z:
            body = z.read(200_000_001)
        if len(body) > 200_000_000:
            raise NetError("Instrument list is larger than expected")
        found = {r["trading_symbol"]: r["instrument_key"] for r in json.loads(body) if r.get("segment") == "NSE_EQ"}
        db.cache_put("upstox_keys", found)
    return found

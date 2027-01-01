"""Live prices from Upstox, Zerodha Kite or free delayed public data.

Every feed returns {symbol: Quote}. `ts` is when the price traded, not when we
asked, so stale data can be recognised everywhere downstream.

With Upstox, the shares on screen are streamed (stream.py) and requests only fill
the gaps. Screens use quotes(wait=False), which answers at once from memory.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime

from .. import clock, config, db, edition, vault
from ..net import NetError, get
from . import stream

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
    book_ts: float = 0.0  # when the exchange feed sent this order book, 0 if it did not say
    got: float = 0.0  # when it reached this computer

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
        """Requests left out of the 2,000 Upstox allows a user in any 30 minutes. The server takes
        half of them, because the desktop app may run with the same account at the same time."""
        since = time.time() - 1800
        return (1000 if edition.TEST_ONLY else 2000) - sum(1 for t in list(self._calls) if t > since)

    def ready(self) -> str:
        token = vault.get("upstox_token")
        if not token:
            return "Paste your Upstox Analytics Token in Settings."
        expiry = token_expiry(token)
        if expiry and expiry < time.time():
            return "Your Upstox token has expired. Generate a new one."
        return ""

    def _get(self, path: str, params=None) -> dict:
        """Prices are worthless when late, so these requests give up quickly."""
        token = vault.get("upstox_token")
        if not token:
            raise NetError("Upstox is not connected")
        self._calls.append(time.time())
        try:
            raw = get(f"https://api.upstox.com{path}", params=params, connect=3, timeout=5, retries=1,
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        except NetError as exc:
            if exc.status == 401:
                raise NetError("Upstox rejected the token. Generate a new one in Settings.", 401) from None
            if exc.status == 429:
                raise NetError("Upstox's limit of requests is used up. Prices return within minutes", 429) from None
            raise
        return json.loads(raw).get("data") or {}

    def address(self) -> str:
        """A one-time address for the live stream. It works like a password, so it is never logged."""
        found = self._get("/v3/feed/market-data-feed/authorize")
        return str(found.get("authorized_redirect_uri") or found.get("authorizedRedirectUri") or "")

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
                                    float(q.get("upper_circuit_limit") or 0), float(q.get("lower_circuit_limit") or 0), *_day(q), _stamp(q.get("timestamp")), time.time())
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
                                       float(q.get("upper_circuit_limit") or 0), float(q.get("lower_circuit_limit") or 0), *_day(q), _stamp(q.get("timestamp")), time.time())
        return out


FEEDS = {f.name: f for f in (PublicFeed(), UpstoxFeed(), KiteFeed())}
_quotes: dict[str, Quote] = {}
_asked: dict[str, float] = {}
_failed: set[str] = set()  # the newest request for these failed, so only screens may show the old price
_lock = threading.Lock()
_later: dict[str, dict] = {}  # shares to fetch in the background
_wake = threading.Event()
_fetcher: threading.Thread | None = None
FOLLOW = 200  # longer lists than this are looked up, not streamed
RECHECK = 60.0  # seconds between ordinary requests for streamed shares: circuit limits are not in the stream
last_error = ""
_kite_down = (0.0, "")  # retry Kite after this time, and why it failed
RETRY = 60.0
listeners: list = []  # called with (symbol, Quote) for every streamed price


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
        _failed.clear()
        _later.clear()
    stream.reset()


def _fetch(need: list[dict]) -> None:
    """Ask the selected feed for these prices and remember the answer.
    If Zerodha fails, Upstox takes over when it is connected, and the screen says so."""
    global last_error, _kite_down
    feed, now, problem = active(), time.time(), ""
    try:
        try:
            got = feed.quotes(need)
        except Exception as exc:
            if feed.name != "kite" or FEEDS["upstox"].ready():
                raise
            log.warning("Kite prices failed, using Upstox: %s", type(exc).__name__)
            reset()
            _kite_down = (now + RETRY, str(exc) if isinstance(exc, NetError) else "Zerodha did not return prices")
            feed = FEEDS["upstox"]
            got = feed.quotes(need)
    except Exception as exc:
        log.warning("Quote fetch failed: %s", type(exc).__name__)
        problem = str(exc) if isinstance(exc, NetError) else f"{feed.label} did not return prices"
        got = {}
    with _lock:
        if active() is not feed:  # the source was changed while we waited
            return
        last_error = problem
        for i in need:
            symbol = i["symbol"]
            _asked[symbol] = now
            q, had = got.get(symbol), _quotes.get(symbol)
            if q:
                # A streamed price may be newer than this answer. Then only the limits are news.
                newer = had and feed.name == "upstox" and stream.covers(symbol) and had.ts > q.ts
                book = {} if had and had.book_ts > q.book_ts else {k: getattr(q, k) for k in ("bids", "asks", "book_ts", "got")}
                _quotes[symbol] = replace(had, upper=q.upper, lower=q.lower, **book) if newer else q
                _failed.discard(symbol)
            elif problem and not (feed.name == "upstox" and stream.covers(symbol)):
                _failed.add(symbol)


def _streamed(symbol: str, t: stream.Tick) -> None:
    """A price arrived by itself."""
    global last_error
    with _lock:
        last_error = ""  # an earlier request failed, but prices are here again
        had = _quotes.get(symbol)
        o, h, l = t.day or (0.0, 0.0, 0.0)
        q = _quotes[symbol] = Quote(t.price, t.prev or (had.prev_close if had else t.price), t.ts or (had.ts if had else 0.0), t.volume, t.bids or [], t.asks or [],
                                    had.upper if had else 0.0, had.lower if had else 0.0, o, h, l, t.sent, time.time())
        _failed.discard(symbol)
    for heard in listeners:
        try:
            heard(symbol, q)
        except Exception as exc:  # a listener must never stop the prices
            log.warning("Price listener: %s", type(exc).__name__)


def _follow(items: list[dict]) -> None:
    upstox = FEEDS["upstox"]
    # Only shares whose key is known without a download. Bonds barely trade anyway.
    stream.follow({i["symbol"]: key for i in items if (i.get("kind") == "index" or i.get("isin", "").startswith("IN")) and (key := upstox.key(i))})


def streaming(items: list[dict] | None = None) -> bool:
    """Do prices arrive by themselves right now, for all of these?"""
    return active().name == "upstox" and stream.running() and all(stream.covers(i["symbol"]) for i in items or [])


def _background() -> None:
    while True:
        _wake.wait(5)
        _wake.clear()
        with _lock:
            need = dict(_later)
        if need:
            try:
                _fetch(list(need.values()))
            except Exception as exc:
                log.warning("Background prices: %s", type(exc).__name__)
        with _lock:
            for symbol in need:
                _later.pop(symbol, None)


def _fetch_later(items: list[dict]) -> None:
    global _fetcher
    with _lock:
        new = [i for i in items if i["symbol"] not in _later]
        _later.update({i["symbol"]: i for i in new})
        if new and (_fetcher is None or not _fetcher.is_alive()):
            _fetcher = threading.Thread(target=_background, daemon=True)
            _fetcher.start()
    if new:
        _wake.set()


def quotes(items: list[dict], max_age: float | None = None, wait: bool = True) -> dict[str, Quote]:
    """Prices from the selected feed: streamed ones, or any fetched within `max_age` seconds.

    With `wait`, missing ones are requested now, and any that fail are left out:
    silently acting on an old price would be dangerous. Pass max_age=0 to ask even
    for streamed shares, as before a real order. Without `wait` the answer is
    immediate. It may hold older prices, which carry the time they traded, while
    newer ones are on their way."""
    feed = active()
    max_age = max_age if max_age is not None else (2.0 if feed.realtime else 60.0)
    if feed.name == "upstox" and len(items) <= FOLLOW and clock.is_session_time():
        _follow(items)
    now, need, check = time.time(), [], []
    with _lock:
        for i in items:
            symbol, age = i["symbol"], now - _asked.get(i["symbol"], 0)
            if age < max_age:
                continue
            if max_age > 0 and symbol in _quotes and symbol in _asked and feed.name == "upstox" and stream.covers(symbol):
                if age > RECHECK:
                    check.append(i)
            else:
                need.append(i)
    if need and wait:
        _fetch(need)
    late = check if wait else check + need
    if late:
        _fetch_later(late)
    with _lock:
        return {i["symbol"]: _quotes[i["symbol"]] for i in items if i["symbol"] in _quotes and not (wait and i["symbol"] in _failed)}


def start(stop: threading.Event) -> None:
    """Keep Upstox's live stream open during market hours."""
    def wanted() -> bool:
        return clock.is_session_time() and active().name == "upstox" and not FEEDS["upstox"].ready()
    threading.Thread(target=stream.loop, args=(stop, FEEDS["upstox"].address, _streamed, wanted), daemon=True).start()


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

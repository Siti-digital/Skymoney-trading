"""Upstox's live stream: every new price arrives by itself, usually well under half
a second after the trade.

One thread owns the connection. It follows the shares someone is looking at,
forgets them a few minutes after nobody asks, and reconnects by itself. A price
counts as live only while messages keep arriving. NIFTY changes several times a
second, so a few silent seconds mean the line is dead and the ordinary requests in
feeds.py take over until it is back.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass

from .. import clock
from ..net import NetError, stream

log = logging.getLogger("skymoney")
MOST = 600  # shares followed at once. Upstox allows 2,000 with full detail
KEEP = 180.0  # seconds a share is followed after the last request for it
QUIET = 3.0  # seconds without a message before prices stop counting as live
DEAD = 6.0  # and before the connection is replaced


def _shape():
    """Upstox's message layout (MarketDataFeedV3.proto), limited to the parts we read."""
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
    kind = descriptor_pb2.FieldDescriptorProto
    file = descriptor_pb2.FileDescriptorProto(name="skymoney_upstox_v3.proto", package="skymoney.upstox", syntax="proto3")
    layout = {
        "Ltpc": [("ltp", 1, "double"), ("ltt", 2, "int64"), ("cp", 4, "double")],
        "Level": [("bidQ", 1, "int64"), ("bidP", 2, "double"), ("askQ", 3, "int64"), ("askP", 4, "double")],
        "Levels": [("rows", 1, "*Level")],
        "Bar": [("interval", 1, "string"), ("open", 2, "double"), ("high", 3, "double"), ("low", 4, "double"), ("close", 5, "double")],
        "Bars": [("rows", 1, "*Bar")],
        "Share": [("ltpc", 1, "Ltpc"), ("levels", 2, "Levels"), ("bars", 4, "Bars"), ("vtt", 6, "int64")],
        "Index": [("ltpc", 1, "Ltpc"), ("bars", 2, "Bars")],
        "Full": [("share", 1, "Share"), ("index", 2, "Index")],
        "Feed": [("ltpc", 1, "Ltpc"), ("full", 2, "Full")],
        "Entry": [("key", 1, "string"), ("value", 2, "Feed")],
        "Answer": [("type", 1, "int32"), ("feeds", 2, "*Entry"), ("currentTs", 3, "int64")],
    }
    plain = {"double": kind.TYPE_DOUBLE, "int64": kind.TYPE_INT64, "int32": kind.TYPE_INT32, "string": kind.TYPE_STRING}
    for name, fields in layout.items():
        m = file.message_type.add(name=name)
        for field, number, what in fields:
            f = m.field.add(name=field, number=number, label=kind.LABEL_REPEATED if what[0] == "*" else kind.LABEL_OPTIONAL)
            if what in plain:
                f.type = plain[what]
            else:
                f.type, f.type_name = kind.TYPE_MESSAGE, f".skymoney.upstox.{what.lstrip('*')}"
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("skymoney.upstox.Answer"))


_answer = None


@dataclass
class Tick:
    price: float
    ts: float  # when it traded
    prev: float  # yesterday's close
    volume: float = 0.0
    bids: list | None = None
    asks: list | None = None
    day: tuple[float, float, float] | None = None  # today's open, high and low
    sent: float = 0.0  # when the exchange feed sent this picture, which is not when the last trade happened


def read(raw: bytes) -> dict[str, Tick]:
    """{Upstox key: Tick} in one message. Raises ValueError if it makes no sense."""
    global _answer
    from google.protobuf.message import DecodeError
    if _answer is None:
        _answer = _shape()
    try:
        found = _answer.FromString(raw)
    except DecodeError:
        raise ValueError("Unreadable stream message") from None
    out = {}
    for e in found.feeds:
        full = e.value.full
        share = full.share if full.HasField("share") else None
        body = share or (full.index if full.HasField("index") else e.value)
        p = body.ltpc
        if not p.ltp > 0:
            continue
        t = Tick(p.ltp, p.ltt / 1000, p.cp, sent=found.currentTs / 1000)
        if share or full.HasField("index"):
            bar = next((b for b in body.bars.rows if b.interval == "1d"), None)
            t.day = (bar.open, bar.high, bar.low) if bar else None
        if share:
            t.volume = float(share.vtt)
            rows = share.levels.rows
            t.bids = [[r.bidP, float(r.bidQ)] for r in rows if r.bidP > 0 and r.bidQ > 0]
            t.asks = [[r.askP, float(r.askQ)] for r in rows if r.askP > 0 and r.askQ > 0]
        out[e.key] = t
    return out


_lock = threading.Lock()
_wanted: dict[str, list] = {}  # symbol: [Upstox key, when last asked for]
_live: set[str] = set()  # symbols whose price came over the connection in use
_heard = 0.0  # when the last message arrived
_changed = threading.Event()  # the list of shares, or the token, is new
_restart = threading.Event()
opened = 0  # connections made, for tests and the log


def follow(keys: dict[str, str]) -> None:
    """Keep these {symbol: Upstox key} streaming. Cheap enough to call all the time."""
    now, new = time.monotonic(), False
    with _lock:
        for symbol, key in keys.items():
            if symbol in _wanted:
                _wanted[symbol][1] = now
            elif len(_wanted) < MOST:
                _wanted[symbol] = [key, now]
                new = True
    if new:
        _changed.set()


def followed() -> list[str]:
    with _lock:
        return list(_wanted)


def running() -> bool:
    """Are messages arriving right now?"""
    return bool(_live) and time.monotonic() - _heard < QUIET


def covers(symbol: str) -> bool:
    return symbol in _live and running()


def reset() -> None:
    """Forget everything and connect again, for example with a new token."""
    global _live
    with _lock:
        _wanted.clear()
        _live = set()
    _restart.set()
    _changed.set()


def _send(ws, what: str, keys: list[str]) -> None:
    for n in range(0, len(keys), 100):
        data = {"mode": "full", "instrumentKeys": keys[n:n + 100]}
        ws.send(json.dumps({"guid": uuid.uuid4().hex[:20], "method": what, "data": data}).encode())


def _serve(ws, stop: threading.Event, sink, wanted) -> None:
    """Read one connection until it dies, or is no longer wanted."""
    global _live, _heard
    sent: dict[str, str] = {}  # Upstox key: symbol
    start = _heard = checked = time.monotonic()
    traded = False  # has anything traded today? On a holiday silence is normal
    today = clock.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    while not stop.is_set() and not _restart.is_set():
        now = time.monotonic()
        if _changed.is_set() or now - checked > 10:
            _changed.clear()
            checked = now
            if not wanted():
                return
            with _lock:
                for symbol in [s for s, (_, at) in _wanted.items() if now - at > KEEP]:
                    del _wanted[symbol]
                want = {key: symbol for symbol, (key, _) in _wanted.items()}
            gone, new = [k for k in sent if k not in want], [k for k in want if k not in sent]
            if gone:
                _live = _live - {sent[k] for k in gone}
                _send(ws, "unsub", gone)
            if new:
                _send(ws, "sub", new)
            sent = want
        try:
            raw = ws.recv(timeout=0.25)
        except TimeoutError:
            if time.monotonic() - max(_heard, start) > (DEAD if traded else 60.0):
                raise NetError("The stream went silent") from None
            continue
        if not isinstance(raw, bytes):
            continue
        ticks = read(raw)
        if _restart.is_set():  # prices of the old token or feed
            return
        _heard = time.monotonic()
        fresh = set()
        for key, t in ticks.items():
            symbol = sent.get(key)
            if symbol:
                sink(symbol, t)
                fresh.add(symbol)
                traded = traded or t.ts >= today
        if not fresh <= _live:
            _live = _live | fresh


def loop(stop: threading.Event, address, sink, wanted) -> None:
    """Hold the stream open while `wanted()` says so. `address()` asks Upstox for a one-time address."""
    global _live, opened
    pause = 1.0
    while not stop.is_set():
        _restart.clear()
        if not wanted() or not followed():
            _changed.wait(1.0)
            _changed.clear()
            continue
        began = time.monotonic()
        try:
            ws = stream(address())
            opened += 1
            _changed.set()
            try:
                _serve(ws, stop, sink, wanted)
            finally:
                _live = set()
                threading.Thread(target=ws.close, daemon=True).start()  # a dead line can take a second to close
            pause = 1.0
        except Exception as exc:  # closed by Upstox, no internet, or a refused token
            if time.monotonic() - began > 60:
                pause = 1.0
            log.warning("Live stream: %s, trying again in %.0f s", exc if isinstance(exc, NetError) else type(exc).__name__, pause)
            _restart.wait(pause)
            pause = min(60.0, pause * 2)

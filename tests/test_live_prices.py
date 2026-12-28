"""Live prices: no stalled connection, dead stream or slow file may freeze the screen or pass off an old price as new."""
import socket
import struct
import threading
import time

import pytest

from skymoney import api, bot, clock, net
from skymoney.data import feeds, indices, stream
from skymoney.net import NetError

REL = {"symbol": "RELIANCE", "name": "Reliance", "isin": "INE002A01018", "kind": "equity", "close": 100.0}
RACE = net.race  # the tests' offline guard replaces it


@pytest.fixture
def upstox(monkeypatch):
    """Market open, Upstox chosen, and a scripted answer to every request."""
    feeds.reset()
    feeds.last_error = ""
    monkeypatch.setattr(clock, "is_session_time", lambda at=None: True)
    monkeypatch.setattr(feeds, "active", lambda: feeds.FEEDS["upstox"])
    monkeypatch.setattr(feeds.FEEDS["upstox"], "ready", lambda: "", raising=False)
    box = {"calls": [], "price": 100.0, "fail": False, "ts": 1000.0, "hold": None}

    def answer(items):
        box["calls"].append([i["symbol"] for i in items])
        if box["hold"]:
            box["hold"].wait(5)
        if box["fail"]:
            raise NetError("Could not reach api.upstox.com (ConnectTimeout)")
        return {i["symbol"]: feeds.Quote(box["price"], 99, box["ts"], upper=110, lower=90) for i in items}
    monkeypatch.setattr(feeds.FEEDS["upstox"], "quotes", answer)
    yield box
    if box["hold"]:
        box["hold"].set()
    until(lambda: not feeds._later)
    feeds.reset()
    stream._heard = 0.0


def until(test, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.01)
    return False


def tick(symbol, price, ts):
    feeds._streamed(symbol, stream.Tick(price, ts, 99.0, 5000.0, [[price, 1.0]], [[price + 1, 2.0]], (98.0, 120.0, 97.0)))
    stream._live = stream._live | {symbol}
    stream._heard = time.monotonic()


# ---------- opening a connection ----------

def server():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    return s


def test_a_hanging_address_does_not_hold_up_a_good_one(monkeypatch):
    s = server()
    port = s.getsockname()[1]
    # 10.255.255.1 never answers: the stalled address of a real morning
    monkeypatch.setattr(net, "_addresses", lambda *a: [(socket.AF_INET, ("10.255.255.1", port)), (socket.AF_INET, ("127.0.0.1", port))])
    net._best.pop("x", None)
    began = time.monotonic()
    got = RACE("x", port, 5)
    assert got.getpeername() == ("127.0.0.1", port) and time.monotonic() - began < 1.5
    got.close()
    began = time.monotonic()
    RACE("x", port, 5).close()  # the winner goes first next time
    assert time.monotonic() - began < 0.2
    s.close()


def test_a_dead_host_gives_up_in_time(monkeypatch):
    monkeypatch.setattr(net, "_addresses", lambda *a: [(socket.AF_INET, ("10.255.255.1", 443))])
    began = time.monotonic()
    with pytest.raises(OSError):
        RACE("y", 443, 1.0)
    assert time.monotonic() - began < 2


def test_orders_never_use_an_old_connection(monkeypatch):
    asked = []

    class Reply:
        is_redirect, status_code, headers = False, 200, {}

        def iter_content(self, n):
            return [b"{}"]

    class Session:
        def request(self, *a, **k):
            return Reply()

        def close(self):
            pass
    monkeypatch.setattr(net, "_session", lambda host="", reuse=False: asked.append(reuse) or Session())
    net._spare.clear()
    net.request("GET", "https://api.kite.trade/quote")
    assert len(net._spare["api.kite.trade"]) == 1
    net.request("POST", "https://api.kite.trade/orders/regular")
    assert asked == [True, False] and len(net._spare["api.kite.trade"]) == 1  # and an order's connection is not kept
    net._spare.clear()


def test_the_stream_only_opens_to_upstox():
    for url in ("ws://wsfeeder-api.upstox.com/x", "wss://evil.example/x", "wss://wsfeeder-api.upstox.com.evil.example/x", "https://api.upstox.com/x"):
        with pytest.raises(NetError, match="Blocked"):
            net.stream(url)


# ---------- reading the stream ----------

def pb(number, value):
    """One protobuf field, written by hand so the reader is checked against the wire format itself."""
    def var(n):
        out = b""
        while True:
            out += bytes([n & 127 | (128 if n > 127 else 0)])
            n >>= 7
            if not n:
                return out
    if isinstance(value, float):
        return var(number << 3 | 1) + struct.pack("<d", value)
    if isinstance(value, int):
        return var(number << 3) + var(value)
    value = value.encode() if isinstance(value, str) else value
    return var(number << 3 | 2) + var(len(value)) + value


def message(key="NSE_EQ|INE002A01018", price=1228.6):
    ltpc = pb(1, price) + pb(2, 1798446665738) + pb(3, 10) + pb(4, 1228.8)
    book = pb(1, pb(1, 14) + pb(2, 1228.6) + pb(3, 88) + pb(4, 1228.7)) + pb(1, pb(3, 5) + pb(4, 1228.8))
    bars = pb(1, pb(1, "1d") + pb(2, 1228.0) + pb(3, 1237.7) + pb(4, 1220.1) + pb(5, price)) + pb(1, pb(1, "I1") + pb(2, 1.0))
    share = pb(1, ltpc) + pb(2, book) + pb(4, bars) + pb(5, 1231.0) + pb(6, 5548587)
    return pb(1, 1) + pb(2, pb(1, key) + pb(2, pb(2, pb(1, share)) + pb(4, 1))) + pb(3, 1798446667807)


def test_a_share_message_is_read_in_full():
    t = stream.read(message())["NSE_EQ|INE002A01018"]
    assert (t.price, t.ts, t.prev, t.volume, t.day) == (1228.6, 1798446665.738, 1228.8, 5548587.0, (1228.0, 1237.7, 1220.1))
    assert t.bids == [[1228.6, 14.0]] and t.asks == [[1228.7, 88.0], [1228.8, 5.0]]


def test_an_index_message_and_broken_ones():
    index = pb(2, pb(1, "NSE_INDEX|Nifty 50") + pb(2, pb(2, pb(2, pb(1, pb(1, 25315.45) + pb(2, 1798446667000) + pb(4, 25280.4))))))
    t = stream.read(index)["NSE_INDEX|Nifty 50"]
    assert t.price == 25315.45 and t.prev == 25280.4 and t.bids is None and t.day is None
    assert stream.read(message(price=0.0)) == {} and stream.read(b"") == {}
    with pytest.raises(ValueError):
        stream.read(message()[:-20])


class Line:
    """A pretend connection."""
    def __init__(self, *messages):
        self.messages, self.sent, self.closed = list(messages), [], False

    def send(self, raw):
        self.sent.append(raw)

    def recv(self, timeout):
        if self.messages:
            return self.messages.pop(0)
        time.sleep(0.01)
        raise TimeoutError

    def close(self):
        self.closed = True


def test_it_subscribes_streams_and_reconnects(upstox, monkeypatch):
    monkeypatch.setattr(stream, "DEAD", 0.2)
    monkeypatch.setattr(stream.clock, "now", lambda: clock.datetime.fromtimestamp(1798446665, clock.IST))
    lines = []
    monkeypatch.setattr(stream, "stream", lambda url: lines.append(Line(message(price=100.0 + len(lines)))) or lines[-1])
    stop = threading.Event()
    feeds.quotes([REL])
    runner = threading.Thread(target=stream.loop, args=(stop, lambda: "wss://x", feeds._streamed, lambda: True), daemon=True)
    runner.start()
    assert until(lambda: feeds._quotes["RELIANCE"].price == 100.0 and stream.covers("RELIANCE"))
    assert b"INE002A01018" in lines[0].sent[0] and b'"full"' in lines[0].sent[0]
    assert until(lambda: len(lines) > 1 and lines[0].closed, 4)  # silent for too long: replaced
    assert until(lambda: feeds._quotes["RELIANCE"].price == 101.0)
    stop.set()
    runner.join(3)
    assert not runner.is_alive() and not stream._live


# ---------- which price wins ----------

def test_streamed_prices_cost_no_requests_and_keep_the_limits(upstox):
    assert feeds.quotes([REL])["RELIANCE"].price == 100
    tick("RELIANCE", 105.0, 2000.0)
    for _ in range(3):
        feeds._asked["RELIANCE"] = time.time() - 30
        q = feeds.quotes([REL])["RELIANCE"]
    assert (q.price, q.ts, q.upper, q.lower, q.high) == (105.0, 2000.0, 110, 90, 120.0) and len(upstox["calls"]) == 1
    assert feeds.streaming([REL]) and not feeds.streaming([REL, indices.NIFTY])


def test_a_silent_stream_hands_over_to_requests(upstox):
    feeds.quotes([REL])
    tick("RELIANCE", 105.0, 2000.0)
    stream._heard -= stream.QUIET + 1
    feeds._asked["RELIANCE"] = 0
    upstox.update(price=106.0, ts=3000.0)
    assert not feeds.streaming() and feeds.quotes([REL])["RELIANCE"].price == 106


def test_an_older_answer_never_replaces_a_newer_streamed_price(upstox):
    feeds.quotes([REL])
    tick("RELIANCE", 105.0, 2000.0)
    assert feeds.quotes([REL], 0)["RELIANCE"].price == 105.0 and len(upstox["calls"]) == 2  # an order always asks


def test_actions_get_no_price_after_a_failure_but_screens_see_the_old_one_with_its_time(upstox):
    feeds.quotes([REL])
    upstox["fail"] = True
    feeds._asked["RELIANCE"] = 0
    assert feeds.quotes([REL]) == {} and "Could not reach" in feeds.last_error
    assert feeds.quotes([REL]) == {}  # also while the failure is recent
    assert feeds.quotes([REL], wait=False)["RELIANCE"].ts == 1000.0
    tick("RELIANCE", 105.0, 2000.0)
    assert feeds.last_error == "" and feeds.quotes([REL])["RELIANCE"].price == 105.0  # the stream is back first
    stream._live = set()
    upstox["fail"] = False
    feeds._asked["RELIANCE"] = 0
    assert feeds.quotes([REL])["RELIANCE"].price == 100 and feeds.last_error == ""


def test_a_stuck_request_does_not_hold_up_the_screen(upstox):
    upstox["hold"] = threading.Event()
    began = time.monotonic()
    assert feeds.quotes([REL], wait=False) == {}
    assert feeds.quotes([REL], wait=False) == {} and time.monotonic() - began < 0.2
    upstox["hold"].set()
    assert until(lambda: feeds.quotes([REL], wait=False))
    assert upstox["calls"] == [["RELIANCE"]]  # asked once, not once per look


def test_an_answer_from_the_old_source_is_thrown_away(upstox, monkeypatch):
    upstox["hold"] = threading.Event()
    feeds.quotes([REL], wait=False)
    assert until(lambda: upstox["calls"])
    monkeypatch.setattr(feeds, "active", lambda: feeds.FEEDS["kite"])
    upstox["hold"].set()
    until(lambda: not feeds._later)
    assert "RELIANCE" not in feeds._quotes


def test_long_lists_are_not_streamed(upstox):
    feeds.quotes([REL | {"symbol": f"S{n}"} for n in range(feeds.FOLLOW + 1)])
    assert stream.followed() == []


# ---------- the screen ----------

@pytest.fixture
def app(upstox, monkeypatch):
    a = api.Api(allow_power=False)
    monkeypatch.setattr(a, "_lookup", lambda s: REL if s == "RELIANCE" else None)
    monkeypatch.setattr(indices, "_daily", lambda: {"day": "2020-01-01", "rows": {}})
    return a


def test_ticks_answer_from_memory(app, upstox):
    app.ticks(["RELIANCE", "Nifty 50", "NOPE", 5, "<b>"])
    assert until(lambda: "RELIANCE" in app.ticks(["RELIANCE"])["data"]["prices"])
    tick("RELIANCE", 105.0, 2000.0)
    got = app.ticks(["RELIANCE", "Nifty 50", "^NSEI"])["data"]
    assert got["prices"]["RELIANCE"][0] == 105.0 and round(got["prices"]["RELIANCE"][1], 2) == 6.06
    assert got["prices"]["Nifty 50"] == got["prices"]["^NSEI"] and got["tick_at"] == 1000.0
    assert not app.ticks("RELIANCE")["ok"]


def test_the_screen_state_never_waits_for_a_stuck_account(app, monkeypatch):
    gate = threading.Event()
    assert app.state()["data"]["money"]["cash"] > 0
    monkeypatch.setattr(api.paper, "summary", lambda lookup: gate.wait(5) and None)
    app.state()
    began = time.monotonic()
    s = app.state()["data"]
    assert time.monotonic() - began < 1 and s["money"]["cash"] > 0  # the last known figure
    gate.set()


def test_the_bot_speeds_up_only_when_all_its_shares_stream(upstox, monkeypatch):
    monkeypatch.setattr(bot, "_groups", {"x": 1})
    monkeypatch.setattr(bot, "_items", lambda: [REL])
    assert bot.pause() >= 2
    feeds.quotes([REL])
    tick("RELIANCE", 105.0, 2000.0)
    assert bot.pause() == 0.5

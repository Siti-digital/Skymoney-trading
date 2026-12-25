"""Day trades against a make-believe Zerodha that keeps its own order book and positions.

Every test here is a way real money could be left without a stop loss, or a new
position could open by itself. Nothing can reach the real Zerodha.
"""
import time

import pytest
from test_brokers import ITEM, market, step  # noqa: F401  (market is a fixture)

from skymoney import clock, db, momentum
from skymoney.api import Api
from skymoney.broker import guard, kite, paper
from skymoney.data.feeds import Quote


class FakeZerodha:
    def __init__(self):
        self.book, self.net, self.hold, self.gtt, self.sent = [], {}, [], [], []
        self.stop_status, self.down, self.timeout = "TRIGGER PENDING", False, False

    def call(self, method, path, *, params=None, data=None, auth=True, plan=None):
        if path == "/orders" and method == "GET":
            return [dict(o) for o in self.book]
        if path.startswith("/orders/"):
            if self.down:
                raise kite.KiteError("Could not reach Zerodha")
            if method == "POST":
                o = {"order_id": f"O{len(self.book) + 1}", "variety": path.split("/")[-1], "filled_quantity": 0, "average_price": 0, **data}
                o["status"] = self.stop_status if data["order_type"] == "SL" else "OPEN"
                self.book.append(o)
                if self.timeout:
                    raise kite.KiteError("No answer", unknown=True)
                return {"order_id": o["order_id"]}
            o = self[path.split("/")[-1]]
            assert o["status"] not in guard.FINAL
            o.update({"status": "CANCELLED"} if method == "DELETE" else data)
            return {}
        if path == "/portfolio/positions":
            return {"net": [{"exchange": e, "tradingsymbol": s, "product": p, "quantity": q, "average_price": 100, "last_price": 100} for (e, s, p), q in self.net.items()], "day": []}
        if path == "/portfolio/holdings":
            return self.hold
        if path == "/user/margins/equity":
            return {"available": {"live_balance": 100_000}}
        if path.startswith("/gtt/triggers"):
            if method != "GET":
                self.sent.append(data)
            return self.gtt if method == "GET" else {"trigger_id": 42}
        raise AssertionError((method, path))

    def __getitem__(self, order_id):
        return next(o for o in self.book if o["order_id"] == order_id)

    def fill(self, order_id, qty=None):
        o = self[order_id]
        assert o["status"] in ("OPEN", "TRIGGER PENDING"), o["status"]
        qty = qty or o["quantity"] - o["filled_quantity"]
        o["filled_quantity"] += qty
        o["average_price"] = 100
        if o["filled_quantity"] == o["quantity"]:
            o["status"] = "COMPLETE"
        key = ("NSE", o["tradingsymbol"], o["product"])
        self.net[key] = self.net.get(key, 0) + (qty if o["transaction_type"] == "BUY" else -qty)

    @property
    def open(self):
        return self.net.get(("NSE", "ABC", "MIS"), 0)

    @property
    def live(self):
        return {o["order_id"]: (o["transaction_type"], o["quantity"] - o["filled_quantity"]) for o in self.book if o["status"] not in guard.FINAL}


@pytest.fixture
def z(monkeypatch):
    fake, real = FakeZerodha(), clock.now
    monkeypatch.setattr(kite, "_call", fake.call)
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    monkeypatch.setattr(kite, "instruments", lambda: {"ABC": {"tick": 0.05, "token": 1, "lot": 1}})
    monkeypatch.setattr(clock, "now", lambda: real().replace(hour=11, minute=0))
    monkeypatch.setattr(clock, "is_session_time", lambda at=None: True)
    monkeypatch.setattr(guard, "_first_pass", False)
    guard._misses.clear()
    guard.set_power(False)
    guard.set_power(True, "POWER")
    yield fake
    guard.set_power(False)


def order(**kw):
    a = {"item": ITEM, "side": "BUY", "qty": 10, "order_type": "LIMIT", "limit": 100.0, "product": "MIS", "stop": None, "target": None, "quote": Quote(100.0, 99.0, time.time())} | kw
    return guard.prepare(**a)


def send(**kw):
    return guard.confirm(order(**kw)["ticket"])["order_id"]


def sell_short(**kw):
    return order(**({"side": "SELL", "short": True, "stop": 103.0, "target": 95.0} | kw))


def opened(z, side="short"):
    """An open day trade of 10 shares. Returns the id of its stop order."""
    first = guard.confirm(sell_short()["ticket"])["order_id"] if side == "short" else send(stop=95.0, target=110.0)
    z.fill(first)
    assert "stop loss placed" in guard.protect_filled()[0]
    (stop, (way, qty)), = z.live.items()
    assert (way, qty) == (("BUY" if side == "short" else "SELL"), 10)
    return stop


@pytest.mark.parametrize("side,close", [("short", {"side": "BUY", "limit": 95.0}), ("long", {"side": "SELL", "limit": 105.0})])
def test_an_order_waiting_at_the_target_dies_when_the_stop_closes_the_trade(z, side, close):
    stop = opened(z, side)
    send(**close)
    guard.protect_filled()
    assert len(z.live) == 2  # both wait side by side while the trade is open
    z.fill(stop)
    assert "leftover orders were cancelled" in guard.protect_filled()[0]
    assert not z.live and z.open == 0
    guard.protect_filled()
    assert db.one("SELECT status FROM protect")["status"] == "closed"


def test_waiting_buy_backs_count_even_while_halted(z):
    opened(z)
    guard.halt()
    send(qty=6, limit=95.0)
    with pytest.raises(guard.GuardError, match="up to 4"):
        order(qty=5)
    send(qty=4, limit=95.0)
    with pytest.raises(guard.GuardError, match="already waiting"):
        order(qty=1)


def test_a_preview_is_checked_again_when_it_is_confirmed(z):
    stop = opened(z)
    ticket = order()["ticket"]
    z.fill(stop)
    with pytest.raises(guard.GuardError, match="changed since the preview"):
        guard.confirm(ticket)
    assert z.open == 0 and not z.live


@pytest.mark.parametrize("extra", [{}, {"stop": 95.0, "target": 110.0}])
def test_buying_a_share_you_sold_short_always_buys_it_back(z, extra):
    opened(z)
    guard.halt()  # closing works during a halt, whatever product the screen sends
    t = order(product="CNC", **extra)
    assert t["cover"] and t["product"] == "MIS" and t["stop"] is None
    z.fill(guard.confirm(t["ticket"])["order_id"])
    assert z.net == {("NSE", "ABC", "MIS"): 0}


@pytest.mark.parametrize("side,close", [("short", {"side": "BUY"}), ("long", {"side": "SELL"})])
def test_a_part_closed_trade_gets_a_smaller_stop(z, side, close):
    stop = opened(z, side)
    z.fill(send(qty=6, **close))
    guard.protect_filled()
    assert z.live == {stop: ("BUY" if side == "short" else "SELL", 4)}
    z.fill(stop)
    assert z.open == 0


def test_a_failed_cancel_is_tried_again(z):
    opened(z)
    z.fill(send())
    z.down = True
    assert guard.protect_filled() == []
    assert "Check in Kite now" in guard.protect_filled()[0]
    assert guard.protect_filled() == []  # said once
    z.down = False
    assert "cancelled" in guard.protect_filled()[0] and not z.live


def test_no_stop_is_placed_for_a_trade_already_closed(z):
    z.fill(guard.confirm(sell_short()["ticket"])["order_id"])
    z.net[("NSE", "ABC", "MIS")] = 0  # bought back in Kite before Skymoney looked
    assert "already closed" in guard.protect_filled()[0]
    assert not z.live


def test_a_stop_still_being_checked_by_zerodha_is_not_forgotten(z):
    z.stop_status = "VALIDATION PENDING"
    opened(z)
    z.net[("NSE", "ABC", "MIS")] = 0
    guard.protect_filled()
    assert not z.live


def test_a_trade_ordered_the_evening_before_is_watched_too(z):
    first = send(stop=95.0, target=110.0)
    with db.tx() as c:
        c.execute("UPDATE protect SET at=?", (time.time() - 86000,))
    z.fill(first)
    guard.protect_filled()
    z.net[("NSE", "ABC", "MIS")] = 0
    guard.protect_filled()
    assert not z.live


def test_the_same_share_on_the_other_exchange_changes_nothing(z):
    stop = opened(z)
    z.net[("BSE", "ABC", "MIS")] = 0
    guard.protect_filled()
    assert list(z.live) == [stop]


def test_a_halt_keeps_a_stop_placed_by_hand(z):
    stop = opened(z)
    z[stop]["tag"] = None
    guard.halt()
    assert list(z.live) == [stop]


def test_the_stop_of_an_open_trade_cannot_be_cancelled_by_mistake(z):
    stop = opened(z)
    with pytest.raises(guard.GuardError, match="guards an open position"):
        guard.cancel(stop)
    z.net[("NSE", "ABC", "MIS")] = 0
    guard.cancel(stop)
    assert not z.live
    with pytest.raises(guard.GuardError, match="not in today"):
        guard.cancel("NOPE")


@pytest.mark.parametrize("status", ["REJECTED", "CANCELLED"])
def test_a_refused_stop_is_shouted_once(z, status):
    z[opened(z)]["status"] = status
    said = [text for _ in range(4) for text in guard.protect_filled()]
    assert len(said) == 1 and "NO STOP LOSS on 10" in said[0]


def test_an_order_without_a_clear_answer_still_gets_its_stop(z):
    t, z.timeout = sell_short()["ticket"], True
    with pytest.raises(guard.GuardError, match="MAY have gone through"):
        guard.confirm(t)
    z.timeout = False
    z.fill("O1")
    said = guard.protect_filled()
    assert "did reach Zerodha" in said[0] and "stop loss placed" in said[1]
    assert z.live == {"O2": ("BUY", 10)}


def test_an_order_that_never_arrived_is_reported(z):
    t, z.timeout = sell_short()["ticket"], True
    with pytest.raises(guard.GuardError):
        guard.confirm(t)
    z.book.clear()
    assert guard.protect_filled() == []
    with db.tx() as c:
        c.execute("UPDATE protect SET at=at-600")
    assert "not in Zerodha's order book" in guard.protect_filled()[0]
    assert guard.protect_filled() == []


@pytest.mark.parametrize("bad", [
    {"limit": 91.0, "stop": 92.0, "target": 85.0},  # it would fill near 100, already past the stop
    {"stop": 110.5, "quote": Quote(100.0, 99.0, time.time() + 60, upper=110.0, lower=90.0)}])
def test_a_stop_that_could_not_work_is_refused(z, bad):
    with pytest.raises(guard.GuardError):
        sell_short(**bad)


def test_the_stop_stays_inside_the_days_limits(z):
    guard.confirm(sell_short(stop=109.5, quote=Quote(100.0, 99.0, time.time(), upper=110.0, lower=90.0))["ticket"])
    z.fill("O1")
    guard.protect_filled()
    assert (z["O2"]["trigger_price"], z["O2"]["price"]) == (109.5, 110.0)


def test_a_waiting_order_blocks_a_short_and_a_waiting_short_blocks_a_buy(z):
    send(stop=95.0, target=110.0)
    with pytest.raises(guard.GuardError, match="still waiting"):
        sell_short()
    guard.cancel("O1")
    guard.confirm(sell_short()["ticket"])
    with pytest.raises(guard.GuardError, match="still waiting"):
        order(product="CNC", stop=95.0, target=110.0)


def test_exits_cover_only_the_shares_left_and_need_a_fresh_price(z):
    z.hold = [{"tradingsymbol": "ABC", "quantity": 10, "t1_quantity": 0, "used_quantity": 6, "average_price": 90, "last_price": 100}]
    z.net[("NSE", "ABC", "CNC")] = -6
    assert guard.prepare_exits(ITEM, 92.0, 118.0, Quote(100.0, 99.0, time.time()))["qty"] == 4
    with pytest.raises(guard.GuardError, match="live price"):
        guard.prepare_exits(ITEM, 92.0, 118.0, Quote(100.0, 99.0, time.time() - 900))


def test_a_pretend_money_fault_never_stops_real_protection(z, monkeypatch):
    def broken(*a):
        raise ZeroDivisionError
    monkeypatch.setattr(paper, "catch_up", broken)
    monkeypatch.setattr(momentum, "step", broken)
    monkeypatch.setattr(momentum, "daily", list)
    api, turns = Api(), iter([False, False, True])
    monkeypatch.setattr(api, "_stop", type("Stop", (), {"wait": lambda s, t: next(turns)})())
    z.fill(guard.confirm(sell_short()["ticket"])["order_id"])
    api._watch()
    assert z.live == {"O2": ("BUY", 10)}


def test_pretend_shorts_and_buys_of_one_share_do_not_mix(market, monkeypatch):  # noqa: F811
    monkeypatch.setattr(paper, "_past_intraday_exit", lambda pos, ts: False)
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real().replace(hour=11, minute=0))
    paper.place(ITEM, "SELL", 10, "LIMIT", 102.0, "MIS", 105.0, 95.0, short=True)
    with pytest.raises(paper.OrderError, match="still waiting"):
        paper.place(ITEM, "BUY", 10, "LIMIT", 98.0, "CNC", 90.0, 110.0)
    with db.tx() as c:  # one that got in earlier is refused when it fills
        c.execute("INSERT INTO orders(symbol,name,kind,side,qty,type,price,product,status,note,placed,blocked,short) VALUES('ABC','Abc','equity','BUY',20,'LIMIT',98,'CNC','PENDING','',?,0,0)", (time.time() - 1,))
    market(102.5)
    step()
    market(97.9)
    step()
    held, = paper.positions()
    assert held["qty"] == -10
    assert db.one("SELECT status FROM orders WHERE side='BUY'")["status"] == "REJECTED"


def test_the_portfolio_shows_the_stop_of_a_day_trade(z):
    opened(z)
    d = Api().portfolio()["data"]
    held, = d["positions"]
    assert (held["qty"], held["stop"], held["plan"]) == (-10, 103.0, None)
    assert len(d["orders"]) == 2


@pytest.mark.parametrize("side", ["short", "long"])
def test_a_part_filled_order_is_guarded_from_its_first_share(z, side):
    first = guard.confirm((sell_short() if side == "short" else order(stop=95.0, target=110.0))["ticket"])["order_id"]
    way = "BUY" if side == "short" else "SELL"
    z.fill(first, 4)
    assert "4 so far, stop loss placed" in guard.protect_filled()[0]
    assert z.live["O2"] == (way, 4)
    assert guard.protect_filled() == []
    z.fill(first, 3)
    guard.protect_filled()
    assert z.live["O2"] == (way, 7)
    z.fill(first)
    assert "10, stop loss placed" in guard.protect_filled()[0]
    assert z.live == {"O2": (way, 10)}
    assert guard.protect_filled() == []


def test_the_rest_of_an_order_is_guarded_after_its_first_part_was_stopped_out(z):
    first = guard.confirm(sell_short()["ticket"])["order_id"]
    z.fill(first, 4)
    guard.protect_filled()
    z.fill("O2")
    assert z.open == 0
    guard.protect_filled()
    z.fill(first)
    guard.protect_filled()
    assert z.open == -6 and z.live == {"O3": ("BUY", 6)}

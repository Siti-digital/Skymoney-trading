"""Short sales, holding periods and changing exits: pretend money first, then the real-order guard."""
# ruff: noqa: F811  (the fixtures come from test_brokers)
import json
import time
from datetime import datetime, timedelta

import pandas as pd
import pytest
from test_brokers import FRESH, ITEM, market, prepare, step, zerodha  # noqa: F401

from skymoney import clock, config, db, holding
from skymoney.broker import guard, kite, paper
from skymoney.data import feeds, prices


def short(qty=100, **kw):
    a = {"kind": "MARKET", "limit": None, "product": "MIS", "stop": 103.0, "target": 95.0} | kw
    return paper.place(ITEM, "SELL", qty, a["kind"], a["limit"], a["product"], a["stop"], a["target"], short=True)


@pytest.fixture(autouse=True)
def morning(monkeypatch):
    """Eleven in the morning, so that a day trade may open."""
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real().replace(hour=11, minute=0))
    monkeypatch.setattr(paper, "_past_intraday_exit", lambda pos, ts: False)


# ---------- pretend money ----------

def test_a_short_sale_gains_when_the_price_falls(market):
    config.update({"ride": False})
    short()
    market(100.0)
    step()
    held, = paper.positions()
    assert held["qty"] == -100 and held["avg"] == pytest.approx(99.9)  # sold a little lower than the last price
    market(94.0)
    step()
    assert not paper.positions()
    done = db.one("SELECT * FROM orders WHERE side='BUY'")
    assert done["note"] == "Target hit" and done["short"] == 1
    assert done["pnl"] == pytest.approx(100 * (99.9 - 94 * 1.001) - done["fees"] - held["fees"], abs=0.02)
    assert paper.account()["cash"] == pytest.approx(1_000_000 + done["pnl"], abs=0.02)


def test_a_short_sale_loses_when_the_price_rises(market):
    short()
    market(100.0)
    step()
    market(108.0)
    step()
    done = db.one("SELECT * FROM orders WHERE side='BUY'")
    assert done["note"] == "Stop loss hit" and done["fill"] == pytest.approx(108 * 1.001) and done["pnl"] < -800


def test_the_account_value_counts_what_a_short_owes(market):
    short()
    market(100.0)
    step()
    market(99.0)
    s = paper.summary(lambda x: ITEM)
    assert s["total"] == pytest.approx(1_000_000 + 100 * (99.9 - 99) - s["positions"][0]["fees"], abs=0.02)
    assert s["positions"][0]["pnl"] > 0 and s["positions"][0]["pnl_pct"] > 0


@pytest.mark.parametrize("bad", [{"stop": None}, {"stop": 99.0}, {"target": 101.0}, {"product": "CNC"}, {"qty": 50_000}, {"qty": 0}])
def test_bad_short_sales_are_refused(market, bad):
    with pytest.raises(paper.OrderError):
        short(**bad)


def test_nothing_held_can_be_shorted_and_covers_are_capped(market):
    short(qty=10)
    with pytest.raises(paper.OrderError, match="still waiting"):
        short(qty=10)
    market(100.0)
    step()
    with pytest.raises(paper.OrderError, match="already hold"):
        short(qty=10)
    with pytest.raises(paper.OrderError, match="more than you sold short"):
        paper.place(ITEM, "BUY", 11, "MARKET", None, "MIS", None, None)
    with pytest.raises(paper.OrderError, match="do not hold"):
        paper.place(ITEM, "SELL", 5, "MARKET", None, "MIS", None, None)
    paper.place(ITEM, "BUY", 4, "MARKET", None, "MIS", None, None)
    market(99.0)
    step()
    assert paper.positions()[0]["qty"] == -6


def test_a_short_left_open_is_closed_at_the_end_of_its_own_day(market, monkeypatch):
    short()
    market(100.0)
    step()
    day = clock.now() - timedelta(days=1)
    with db.tx() as c:
        c.execute("UPDATE positions SET opened=?, checked=?", (day.timestamp(), day.timestamp()))
    f = pd.DataFrame({"open": [100.0], "high": [101.0], "low": [97.0], "close": [98.0], "volume": [1.0]}, index=[pd.Timestamp(day.date())])
    monkeypatch.setattr(prices, "load", lambda symbols: {"ABC": f})
    assert paper.catch_up() == 1 and not paper.positions()
    done = db.one("SELECT * FROM orders WHERE side='BUY'")
    assert done["fill"] == pytest.approx(98 * 1.001) and datetime.fromtimestamp(done["done"], clock.IST).date() == day.date()


def test_changing_the_period_moves_the_exits_and_restarts_the_clock(market):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 95.0, 110.0, holding.clean({"period": "3M", "advised": "6M", "p_target": 0.4}))
    market(100.0)
    step()
    with db.tx() as c:
        c.execute("UPDATE positions SET opened=?", (time.time() - 40 * 86400,))
    before = holding.describe(paper.positions()[0]["plan"], paper.positions()[0]["opened"])
    assert before["label"] == "3 months" and before["advised_label"] == "6 months" and 24 <= before["passed"] <= 30 and before["left"] == 63 - before["passed"]
    paper.set_exits("ABC", 92.0, 118.0, holding.clean({"period": "6M"}), 100.0)
    now = paper.positions()[0]
    after = holding.describe(now["plan"], now["opened"])
    assert (now["stop"], now["target"]) == (92.0, 118.0)
    assert after["period"] == "6M" and after["passed"] == 0 and after["restarted"] and after["held"] == before["passed"] and after["advised"] == "6M"


@pytest.mark.parametrize("stop,target,price", [(101.0, 120.0, 100.0), (90.0, 99.0, 100.0), (120.0, 110.0, None), (-1.0, 110.0, None)])
def test_exits_already_reached_are_refused(market, stop, target, price):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 95.0, 110.0)
    market(100.0)
    step()
    with pytest.raises(paper.OrderError):
        paper.set_exits("ABC", stop, target, {"period": "6M"}, price)
    assert paper.positions()[0]["stop"] == 95.0


@pytest.mark.parametrize("bad", [None, "3M", {"period": "7M"}, {"period": "<b>"}, {}])
def test_unknown_periods_are_dropped(bad):
    assert holding.clean(bad) is None
    assert holding.clean({"period": "1Y", "advised": "zz", "p_target": float("nan")}) == {"period": "1Y", "advised": None, "p_target": None}


# ---------- real money ----------

@pytest.fixture
def power(zerodha, monkeypatch):
    zerodha["gtts"] = []
    monkeypatch.setattr(kite, "gtts", lambda: zerodha["gtts"])
    guard._misses.clear()
    monkeypatch.setattr(guard.clock, "is_session_time", lambda: True)
    guard.set_power(True, "POWER")
    return zerodha


def sell_short(**kw):
    return prepare(**({"side": "SELL", "product": "MIS", "stop": 103.0, "target": 95.0, "short": True} | kw))


def position(qty, product="MIS"):
    return {"tradingsymbol": "ABC", "exchange": "NSE", "product": product, "qty": qty}


def test_a_real_short_needs_the_ticket_and_gets_a_buying_stop(power):
    t = sell_short()
    assert not power["calls"] and t["short"] and t["at_risk"] == 30.0
    guard.confirm(t["ticket"])
    (kind, a, _), = power["calls"]
    assert kind == "order" and a[:5] == ("ABC", "SELL", 10, "LIMIT", "MIS")
    power["orders"] = [{"order_id": "OID1", "status": "COMPLETE", "filled_quantity": 10, "average_price": 100}]
    assert "sold short 10, stop loss placed" in guard.protect_filled()[0]
    _, a, k = power["calls"][-1]
    assert a == ("ABC", "BUY", 10, "SL", "MIS", 106.1, 103.0) and k["tag"] == guard.STOP_TAG


@pytest.mark.parametrize("bad", [{"stop": None}, {"stop": 99.0}, {"stop": 130.0}, {"target": None}, {"target": 101.0}, {"product": "CNC"}, {"side": "BUY"},
                                 {"item": ITEM | {"series": "BE"}}, {"item": ITEM | {"kind": "bond"}}, {"qty": 5000}])
def test_the_guard_refuses_bad_shorts(power, bad):
    with pytest.raises(guard.GuardError):
        sell_short(**bad)
    assert not power["calls"]


def test_shorts_stop_with_the_market_the_halt_and_the_loss_limit(power, monkeypatch):
    power["day_pnl"] = -1e9
    with pytest.raises(guard.GuardError, match="loss limit"):
        sell_short()
    power["day_pnl"] = 0.0
    t = sell_short()
    guard.halt()
    with pytest.raises(guard.GuardError):  # a halt also tears up the waiting ticket
        guard.confirm(t["ticket"])
    with pytest.raises(guard.GuardError, match="halted"):
        sell_short()
    assert not power["calls"]
    guard.set_power(False)
    guard.set_power(True, "POWER")
    monkeypatch.setattr(guard.clock, "is_session_time", lambda: False)
    with pytest.raises(guard.GuardError, match="between 9:15"):
        sell_short()


@pytest.mark.parametrize("where", ["holdings", "positions"])
def test_what_you_own_cannot_be_shorted(power, where):
    power[where] = [{"tradingsymbol": "ABC", "sellable": 5, "qty": 5, "exchange": "NSE", "product": "CNC"}]
    with pytest.raises(guard.GuardError, match="already hold"):
        sell_short()


def test_buying_back_works_while_halted_but_never_more_than_owed(power):
    power["positions"] = [position(-10)]
    guard.halt()
    with pytest.raises(guard.GuardError, match="Buy back up to"):
        prepare(product="MIS", qty=11)
    t = prepare(product="MIS", qty=10, stop=None, target=None)
    assert t["cover"]
    guard.confirm(t["ticket"])
    assert power["calls"][-1][1][:3] == ("ABC", "BUY", 10)
    assert not db.rows("SELECT * FROM protect")  # closing a trade must not start a new stop
    power["positions"] = []
    with pytest.raises(guard.GuardError, match="halted"):
        prepare(product="MIS", qty=10)


def test_real_exits_change_only_through_a_ticket(power):
    power["holdings"] = [{"tradingsymbol": "ABC", "qty": 10, "left": 10, "sellable": 10}]
    power["gtts"] = [{"id": 42, "symbol": "ABC", "status": "active", "type": "two-leg", "triggers": [94.0, 111.0]}]
    t = guard.prepare_exits(ITEM, 92.0, 118.0, FRESH(), {"period": "6M", "advised": "6M", "p_target": 0.4})
    assert not power["calls"] and (t["old_stop"], t["old_target"]) == (94.0, 111.0)
    guard.confirm(t["ticket"])
    assert power["calls"] == [("gtt", ("ABC", 10, 100.0, 92.0, 89.2, 118.0, 42))]  # changes the one in place, so there are never two
    assert json.loads(db.one("SELECT body FROM live_plans WHERE symbol='ABC'")["body"])["period"] == "6M"
    with pytest.raises(guard.GuardError):
        guard.confirm(t["ticket"])


@pytest.mark.parametrize("stop,target", [(101.0, 110.0), (95.0, 99.0), (None, 110.0), (95.0, None), (float("nan"), 110.0)])
def test_bad_real_exits_are_refused(power, stop, target):
    power["holdings"] = [{"tradingsymbol": "ABC", "qty": 10, "left": 10, "sellable": 10}]
    with pytest.raises(guard.GuardError):
        guard.prepare_exits(ITEM, stop, target, FRESH())


def test_exits_are_left_alone_when_kite_holds_something_unexpected(power):
    with pytest.raises(guard.GuardError, match="do not hold"):
        guard.prepare_exits(ITEM, 92.0, 118.0, FRESH())
    power["holdings"] = [{"tradingsymbol": "ABC", "qty": 10, "left": 10, "sellable": 10}]
    power["gtts"] = [{"id": n, "symbol": "ABC", "status": "active", "type": "two-leg", "triggers": [94.0, 111.0]} for n in (1, 2)]
    with pytest.raises(guard.GuardError, match="other GTT"):
        guard.prepare_exits(ITEM, 92.0, 118.0, FRESH())
    guard.set_power(False)
    with pytest.raises(guard.GuardError, match="POWER mode is off"):
        guard.prepare_exits(ITEM, 92.0, 118.0, FRESH())


def test_the_settings_limits_still_apply_to_shorts(power):
    config.update({"power_max_order": 1000})
    with pytest.raises(guard.GuardError, match="above your limit"):
        sell_short(qty=11)


# ---------- did the stop really sell? ----------

def fired(status="triggered", **leg):
    """A stop order as Zerodha lists it after the price reached it."""
    return {"id": 5, "status": status, "type": "two-leg", "symbol": "ABC", "triggers": [95.0, 110.0], "qty": 10, "side": "SELL", "updated": "",
            "fired": {"what": "stop loss", "price": 92.15, "order_id": "", "why": ""} | leg if status == "triggered" else None}


@pytest.fixture
def look(power, monkeypatch):
    """Look again a minute later, every time it is called."""
    power["holdings"] = [{"tradingsymbol": "ABC", "left": 10, "sellable": 10, "qty": 10}]
    for x in (guard.alarms, guard._doubts, guard._quiet):
        x.clear()

    def again():
        monkeypatch.setattr(guard, "_looked", 0.0)
        return guard.watch_exits()
    yield power, again
    guard.alarms.clear(), guard._doubts.clear(), guard._quiet.clear()


def test_a_refused_stop_raises_the_alarm_once_and_places_nothing(look):
    state, again = look
    state["gtts"] = [fired(why="Order price is outside the circuit limits.")]
    text, = again()
    assert "REFUSED" in text and "circuit limits" in text and "NO STOP LOSS" in text and list(guard.alarms.values()) == [text]
    assert not again() and guard.alarms and not state["calls"]
    guard.dismiss("gtt 5")
    assert not guard.alarms and not again() and not guard.alarms


def test_a_stop_order_still_waiting_gets_one_minute(look):
    state, again = look
    state["gtts"] = [fired(order_id="77")]
    state["orders"] = [{"order_id": "77", "status": "OPEN", "transaction_type": "SELL", "product": "CNC", "filled_quantity": 4}]
    assert not again() and not guard.alarms
    text, = again()
    assert "6 shares are NOT SOLD" in text and "92.15" in text
    state["orders"][0] |= {"status": "COMPLETE", "filled_quantity": 10}
    assert not again() and not guard.alarms


@pytest.mark.parametrize("change", [{"holdings": []}, {"gtts": [fired(), fired("active") | {"id": 6}]}, {"gtts": [fired() | {"side": "BUY"}]}, {"gtts": [fired("cancelled")]}, {"gtts": [fired("deleted")]}])
def test_no_alarm_when_nothing_is_wrong(look, change):
    state, again = look
    state["gtts"] = [fired()]
    state.update(change)
    assert not again() and not guard.alarms


@pytest.mark.parametrize("status", ["disabled", "rejected", "expired"])
def test_an_exit_zerodha_switched_off_is_shouted(look, status):
    state, again = look
    state["gtts"] = [fired(status)]
    assert "switched off" in again()[0]


def test_the_stuck_stop_of_a_day_trade_is_noticed(look):
    state, again = look
    state["orders"] = [{"order_id": "9", "status": "OPEN", "order_type": "SL", "transaction_type": "BUY", "product": "MIS"}]
    assert not again()
    assert "NOT BOUGHT BACK" in again()[0]


def test_a_stop_has_room_to_sell_but_stays_inside_the_days_limits():
    q = lambda band: feeds.Quote(100.0, 99.0, time.time(), lower=100 * (1 - band), upper=100 * (1 + band))  # noqa: E731
    assert [guard._room(q(b), ITEM) for b in (.05, .10, .20)] == [.01, .03, .03]
    assert guard._room(FRESH(), ITEM) == .03 and guard._room(FRESH(), ITEM | {"series": "BE"}) == .01

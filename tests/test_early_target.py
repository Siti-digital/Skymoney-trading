"""A target reached early moves the stop there and holds on. And same-day buys can become longterm holdings."""
# ruff: noqa: F811
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_brokers import ITEM
from test_same_day_exit import at, day  # noqa: F401

from skymoney import backtest, clock, config, db, holding, scanner
from skymoney.api import Api
from skymoney.broker import paper
from skymoney.broker.costs import charges
from skymoney.data import prices


def enter(day, side="BUY", product="MIS", period=None, stop=95.0, target=110.0, trail=False, when=(10, 1)):
    config.update({"slippage_bps": 0.0})
    if side == "SELL":
        stop, target = 200 - stop, 200 - target
    paper.place(ITEM, side, 10, "MARKET", None, product, stop, target, holding.clean({"period": period}) if period else None, short=side == "SELL", trail=trail)
    day(100.0, at(*when))


last = lambda: db.one("SELECT * FROM orders ORDER BY id DESC")


@pytest.mark.parametrize("side, way", [("BUY", 1), ("SELL", -1)])
@pytest.mark.parametrize("trail", [True, False])
def test_an_early_target_becomes_the_stop_and_the_gain_grows(day, side, way, trail):
    enter(day, side, trail=trail)
    day(100 + way * 10.2, at(11, 0))
    p, = paper.positions()
    assert p["hit"] == at(11, 0).timestamp() and p["stop"] == 100 + way * 10  # exactly at the target
    day(100 + way * 15, at(11, 30))
    day(100 + way * 13, at(11, 31))
    assert paper.positions()[0]["stop"] == pytest.approx(100 + way * 12.5)  # half the first risk of 5 behind the best price
    day(100 + way * 12.4, at(11, 32))
    done = last()
    assert not paper.positions() and done["note"] == "Target hit early and held on, then its stop hit" and done["pnl"] > 110


def test_a_late_target_or_the_switch_sells_as_before(day):
    enter(day)
    day(110.0, at(12, 39))  # half of the time from 10:01 to 3:15 pm is over at 12:38
    assert last()["note"] == "Target hit"
    config.update({"ride": False})
    day(100.0, at(12, 44))
    paper.place(ITEM, "BUY", 10, "MARKET", None, "MIS", 95.0, 110.0)
    day(100.0, at(12, 45)), day(110.0, at(12, 46))
    assert last()["note"] == "Target hit"


def test_it_still_ends_at_a_quarter_past_three(day):
    enter(day)
    day(111.0, at(11, 0)), day(115.0, at(15, 14)), day(115.0, at(15, 15, 1))
    assert last()["note"] == "Intraday auto square-off"


def test_room_below_the_target(day):
    config.update({"ride_room": 0.2})
    enter(day)
    day(110.0, at(11, 0))
    assert paper.positions()[0]["stop"] == 109.0


def test_a_long_hold_uses_its_own_planned_time(day):
    enter(day, product="CNC", period="6M")
    pos, = paper.positions()
    ts = lambda *d: datetime(*d, 11, tzinfo=clock.IST).timestamp()
    assert holding.early(pos, ts(2027, 2, 26)) and not holding.early(pos, ts(2027, 4, 26))
    assert not holding.early({**pos, "plan": None}, ts(2027, 1, 4))  # no holding period: nobody can say what is early
    day(111.0, at(11, 0))
    assert paper.positions()[0]["hit"]


def test_changing_the_exits_of_a_trade_held_on(day):
    enter(day)
    day(112.0, at(11, 0))
    paper.set_exits("ABC", 108.0, 110.0)  # its old target is no limit any more
    day(109.0, at(11, 1))
    assert paper.positions()[0]["stop"] == 108.0 and paper.positions()[0]["hit"]
    paper.set_exits("ABC", 108.0, 120.0)
    assert paper.positions()[0]["hit"] is None  # a new target counts as a target again
    with pytest.raises(paper.OrderError, match="below the target"):
        paper.set_exits("ABC", 121.0, 120.0)


def test_days_while_the_app_was_closed(day, monkeypatch):
    days = pd.DatetimeIndex(["2026-12-31", "2027-01-01", "2027-01-04"])
    bars = lambda close: pd.DataFrame({"open": [100, 101, 113.0], "high": [101, 114, 113.0], "low": [99, 100, 111.0], "close": [100, close, 112.0], "volume": 1e6}, days)
    enter(day, product="CNC", period="6M")
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": bars(113.0).iloc[:2]})
    assert paper.catch_up() == 0 and paper.positions()[0]["hit"] and paper.positions()[0]["stop"] == 111.5
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": bars(113.0)})
    assert paper.catch_up() == 1 and last()["fill"] == 111.5
    enter(day, product="CNC", period="6M", when=(10, 5))
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": bars(109.0)})  # it closed below: sold at the target
    assert paper.catch_up() == 1 and last()["fill"] == 110.0


def test_a_same_day_buy_becomes_a_holding(day):
    api = Api()
    enter(day)
    cash, fees = paper.account()["cash"], paper.positions()[0]["fees"]
    assert api.test_convert("ABC")["ok"]
    p, more = paper.positions()[0], charges("equity", "BUY", "CNC", 1000.0) - charges("equity", "BUY", "MIS", 1000.0)
    assert (p["product"], p["plan"], p["stop"], p["target"]) == ("CNC", None, 95.0, 110.0)
    assert more > 0 and p["fees"] == pytest.approx(fees + more) and paper.account()["cash"] == pytest.approx(cash - more)
    day(101.0, at(15, 20))
    assert paper.positions()  # not closed at 3:15 pm
    assert not api.test_convert("ABC")["ok"]
    paper.place(ITEM, "SELL", 10, "MARKET", None, "CNC", None, None)
    day(101.0, at(15, 21))
    assert last()["product"] == "CNC" and not paper.positions()


def test_what_cannot_be_converted(day):
    enter(day, "SELL")
    with pytest.raises(paper.OrderError, match="short sale cannot"):
        paper.convert("ABC")
    day(100.0, at(15, 15, 1))
    with pytest.raises(paper.OrderError, match="no same-day trade"):
        paper.convert("ABC")


def test_too_late_to_convert(day):
    enter(day)
    day(101.0, at(14, 0), at(15, 16))  # no trade since, so it is still open
    with pytest.raises(paper.OrderError, match="Too late"):
        paper.convert("ABC")


def test_a_waiting_sale_goes_along(day):
    enter(day)
    paper.place(ITEM, "SELL", 10, "LIMIT", 108.0, "MIS", None, None)
    paper.convert("ABC")
    assert last()["product"] == "CNC"


def test_reanalyze_keeps_a_trade_that_is_held_on(monkeypatch):
    import inspect
    text = inspect.getsource(scanner._review)
    assert text.index("backtest.LEAVE") < text.index("elif rides") < text.index("elif now and")  # Sell votes still come first


def test_backtests_hold_on_as_well():
    p = make_panel(days=420, names=10)
    vote = pd.DataFrame(np.where(np.arange(420)[:, None] % 40 < 30, 0.9, 0.5) * np.ones((420, 10)), p.close.index, p.close.columns)
    plain, ride = (backtest.run(p, vote, backtest.Rules(ride_gap=g, target_r=1.0)) for g in (0.0, 0.5))
    mine = [t for t in ride["trades"] if t["why"] == "Past the target"]
    assert mine and not any(t["why"] == "Past the target" for t in plain["trades"]) and all(t["pct"] > 0 for t in mine)

"""A trade for one day must be over on that day, bought or sold short, however little the share trades."""
# ruff: noqa: F811
from datetime import datetime

import pytest
from test_brokers import ITEM
from test_ranges import market, short  # noqa: F401

from skymoney import clock, config, db, scanner
from skymoney.broker import paper
from skymoney.data import feeds
from skymoney.data.feeds import Quote


def at(hour, minute, second=0):
    return datetime(2026, 12, 31, hour, minute, second, tzinfo=clock.IST)  # a Thursday


@pytest.fixture
def day(monkeypatch):
    """go(price, traded, now): the last trade was at `traded`, and it is `now`."""
    state = {"now": at(10, 0), "q": Quote(100.0, 99.0, at(10, 0).timestamp())}
    monkeypatch.setattr(clock, "now", lambda: state["now"])
    monkeypatch.setattr(paper.time, "time", lambda: state["now"].timestamp())
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {"ABC": state["q"]})

    def go(price, traded, now=None):
        state.update(now=now or traded, q=Quote(price, 99.0, traded.timestamp()))
        return paper.step(lambda s: ITEM)
    return go


def enter(day, side, product="MIS"):
    short = side == "SELL"
    paper.place(ITEM, side, 10, "MARKET", None, product, 105.0 if short else 95.0, 90.0 if short else 110.0, short=short)
    day(100.0, at(10, 1))
    assert len(paper.positions()) == 1


@pytest.mark.parametrize("side, back", [("BUY", "SELL"), ("SELL", "BUY")])
def test_buys_and_short_sales_are_closed_at_a_quarter_past_three(day, side, back):
    enter(day, side)
    day(101.0, at(15, 14, 59))
    assert paper.positions()
    day(101.0, at(15, 15, 1))
    done = db.one("SELECT * FROM orders WHERE side=? ORDER BY id DESC", (back,))
    assert not paper.positions() and done["note"] == "Intraday auto square-off" and done["status"] == "FILLED"


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_a_share_without_a_late_trade_is_closed_at_its_last_price(day, side):
    enter(day, side)
    day(101.0, at(14, 40))
    day(101.0, at(14, 40), at(15, 30))
    assert paper.positions()  # a trade may still come
    day(101.0, at(14, 40), at(15, 31))
    assert not paper.positions()
    assert db.one("SELECT fill FROM orders ORDER BY id DESC")["fill"] == pytest.approx(101 * (1.001 if side == "SELL" else 0.999))


def test_a_delivery_buy_is_kept(day):
    enter(day, "BUY", "CNC")
    day(101.0, at(15, 20), at(15, 40))
    assert paper.positions()


def test_the_intraday_mood_offers_the_plan_that_is_out_the_same_day(short, monkeypatch):
    config.update({"mood": "intraday"})
    scanner.analyse_range("S1", "1D", {})
    row = scanner.ranged["S1", "1D"][0]
    assert row["period"] == "intraday" and row["exact"] is row["plan"]

"""A trailing stop follows the best price, never moves back, and sells when the price turns."""
# ruff: noqa: F811
import numpy as np
import pandas as pd
import pytest
from test_brokers import ITEM
from test_same_day_exit import at, day  # noqa: F401

from skymoney import config, db
from skymoney.analysis import trailing
from skymoney.broker import paper
from skymoney.data import prices


def enter(day, side="BUY", trail=True, product="MIS", stop=95.0, target=130.0):
    short = side == "SELL"
    if short:
        stop, target = 200 - stop, 200 - target
    config.update({"slippage_bps": 0.0})
    paper.place(ITEM, side, 10, "MARKET", None, product, stop, target, short=short, trail=trail)
    day(100.0, at(10, 1))
    return paper.positions()[0]


def test_the_rule_itself():
    assert trailing.follow(1, 100, 98, 101.9, 98, 1, 0.5) == 98  # not yet one risk in profit
    assert trailing.follow(1, 100, 98, 102, 98, 1, 0.5) == 101
    assert trailing.follow(-1, 100, 102, 98, 102, 1, 0.5) == 99
    assert trailing.follow(1, 100, 98, 102, 101.5, 1, 0.5) == 101.5  # never back
    assert trailing.follow(1, 100, 98, 110, 98, 1, 0) == 98 and trailing.follow(1, 100, None, 110, 98, 1, 0.5) == 98 and trailing.follow(1, 100, 101, 110, 98, 1, 0.5) == 98


@pytest.mark.parametrize("side, way", [("BUY", 1), ("SELL", -1)])
def test_it_follows_then_sells_when_the_price_turns(day, side, way):
    enter(day, side)
    stops = []
    for n, gain in enumerate((3, 5, 8, 6, 5.6)):  # the first stop is 5 away, so it begins at 5 and stays 2.5 behind
        day(100 + way * gain, at(10, 5 + n))
        stops.append(paper.positions()[0]["stop"])
    assert stops == [100 - way * 5, 100 + way * 2.5, 100 + way * 5.5, 100 + way * 5.5, 100 + way * 5.5]
    day(100 + way * 5.4, at(10, 20))
    done = db.one("SELECT * FROM orders ORDER BY id DESC")
    assert not paper.positions() and done["note"] == "Trailing stop hit" and done["pnl"] > 0


def test_without_it_the_stop_stays(day):
    enter(day, trail=False)
    day(120.0, at(10, 5))
    assert paper.positions()[0]["stop"] == 95.0
    day(94.0, at(10, 6))
    assert db.one("SELECT note FROM orders ORDER BY id DESC")["note"] == "Stop loss hit"


def test_target_and_quarter_past_three_still_count(day):
    config.update({"ride": False})
    enter(day, target=110.0)
    day(108.0, at(10, 5))
    day(110.0, at(10, 6))
    assert db.one("SELECT note FROM orders ORDER BY id DESC")["note"] == "Target hit"
    enter(lambda price, when: day(100.0, at(11, 1)))
    day(108.0, at(11, 5))
    day(107.0, at(15, 15, 1))
    assert db.one("SELECT note FROM orders ORDER BY id DESC")["note"] == "Intraday auto square-off"


def test_switching_it_and_moving_the_stop_by_hand(day):
    enter(day, trail=False)
    day(110.0, at(10, 5))
    paper.set_exits("ABC", 95.0, 130.0, trail=True)
    day(106.0, at(10, 6))  # only prices after the switch count
    assert paper.positions()[0]["stop"] == 103.5
    paper.set_exits("ABC", 96.0, 130.0)  # a lower stop is yours to choose, and it follows from there
    day(103.0, at(10, 7))
    p = paper.positions()[0]
    assert (p["stop"], p["first_stop"], p["trail"]) == (96.0, 96.0, 1)
    paper.set_exits("ABC", 96.0, 130.0, trail=False)
    day(120.0, at(10, 8))
    assert paper.positions()[0]["stop"] == 96.0
    with pytest.raises(paper.OrderError, match="needs a stop loss"):
        paper.set_exits("ABC", None, 130.0, trail=True)


def test_a_new_first_stop_must_be_on_the_losing_side(day):
    enter(day, trail=False)
    with db.tx() as c:
        c.execute("UPDATE positions SET first_stop=NULL")  # bought before trailing stops existed
    with pytest.raises(paper.OrderError, match="losing side"):
        paper.set_exits("ABC", 101.0, 130.0, trail=True)
    paper.set_exits("ABC", 95.0, 130.0, trail=True)
    assert paper.positions()[0]["first_stop"] == 95.0


def test_buying_more_starts_again_from_the_new_stop(day):
    enter(day, product="CNC")
    day(103.0, at(10, 4))
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 100.0, 130.0, trail=True)
    day(104.0, at(10, 5))
    p = paper.positions()[0]
    assert (p["avg"], p["stop"], p["first_stop"], p["best"]) == (102.0, 103.0, 100.0, 104.0) and p["trail"] == 1  # 2 at risk and already 2 in profit


def test_days_while_the_app_was_closed(day, monkeypatch):
    enter(day, product="CNC")
    days = pd.DatetimeIndex(["2026-12-31", "2027-01-01", "2027-01-04", "2027-01-05"])
    f = pd.DataFrame({"open": [100, 101, 108, 106.0], "high": [101, 110, 108, 107.0], "low": [99, 96, 107.6, 104.0], "close": [100, 107, 107, 105.0], "volume": 1e6}, days)
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": f.iloc[:3]})
    assert paper.catch_up() == 0 and paper.positions()[0]["stop"] == 107.5  # the high of 110 on the first day, less 2.5


def test_the_first_day_back_can_hit_it(day, monkeypatch):
    enter(day, product="CNC")
    days = pd.DatetimeIndex(["2026-12-31", "2027-01-01", "2027-01-04"])
    f = pd.DataFrame({"open": [100, 101, 108.0], "high": [101, 110, 109.0], "low": [99, 96, 104.0], "close": [100, 109, 105.0], "volume": 1e6}, days)
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": f})
    assert paper.catch_up() == 1
    done = db.one("SELECT * FROM orders ORDER BY id DESC")
    assert done["note"] == "Trailing stop hit while the app was closed" and done["fill"] == pytest.approx(107.5)


def test_the_portfolio_says_where_it_begins(day):
    enter(day)
    assert paper.summary(lambda s: ITEM)["positions"][0]["trail_from"] == 105.0


def test_backtests_use_the_same_rule():
    from test_backtest import make_panel

    from skymoney import backtest
    p = make_panel(days=420, names=10)
    vote = pd.DataFrame(np.where(np.arange(420)[:, None] % 40 < 30, 0.9, 0.5) * np.ones((420, 10)), p.close.index, p.close.columns)
    plain, trail = (backtest.run(p, vote, backtest.Rules(trail_gap=g)) for g in (0.0, 0.5))
    assert not any(t["why"] == "Trailing stop" for t in plain["trades"])
    mine = [t for t in trail["trades"] if t["why"] == "Trailing stop"]
    assert mine and np.mean([t["r"] for t in mine]) > 0

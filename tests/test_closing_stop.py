"""A stop loss that counts only at the closing price, the switches of one trade, and the size signs."""
# ruff: noqa: F811
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_brokers import ITEM

from skymoney import backtest, clock, config, db, holding, scanner
from skymoney.analysis import plan, trailing
from skymoney.api import Api
from skymoney.broker import paper
from skymoney.data import feeds, prices, universe
from skymoney.data.feeds import Quote

THU, FRI, MON = (2026, 12, 31), (2027, 1, 1), (2027, 1, 4)


def ts(day, hour, minute=0):
    return datetime(*day, hour, minute, tzinfo=clock.IST)


@pytest.fixture
def go(monkeypatch):
    """go(price, traded, now, before): the last trade, the time, and the close of the day before."""
    state = {"now": ts(THU, 10), "q": Quote(100.0, 99.0, ts(THU, 10).timestamp())}
    monkeypatch.setattr(clock, "now", lambda: state["now"])
    monkeypatch.setattr(paper.time, "time", lambda: state["now"].timestamp())
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {"ABC": state["q"]})
    config.update({"slippage_bps": 0.0})

    def move(price, traded, now=None, before=99.0):
        state.update(now=now or traded, q=Quote(price, before, traded.timestamp()))
        return paper.step(lambda s: ITEM)
    return move


def enter(go, closing=True, trail=False, stop=90.0, target=130.0, period="6M"):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", stop, target, holding.clean({"period": period}), trail=trail, closing=closing)
    go(100.0, ts(THU, 10, 1))
    return pos()


pos = lambda: (paper.positions() or [None])[0]
last = lambda: db.one("SELECT * FROM orders ORDER BY id DESC")
evening = lambda go, price, day=THU: go(price, ts(day, 15, 29), ts(day, 15, 51))


def test_a_dip_that_recovers_does_not_sell(go):
    enter(go)
    go(85.0, ts(THU, 12)), evening(go, 92.0)
    assert pos()["judged"] == ts(THU, 15, 30).timestamp() and last()["side"] == "BUY"


def test_a_close_below_sells_at_the_first_price_of_the_next_day(go):
    enter(go)
    go(89.0, ts(THU, 15, 29), ts(THU, 15, 40))
    assert last()["side"] == "BUY"  # delayed prices may not have shown the last trade yet
    assert evening(go, 89.0) == 1 and last()["status"] == "PENDING" and last()["note"] == f"Closed below its stop loss. {paper.NEXT}"
    go(89.0, ts(THU, 15, 55), ts(THU, 16, 0))  # the closing session of the same day does not fill it
    assert pos() and len(db.rows("SELECT id FROM orders")) == 2
    go(93.0, ts(FRI, 9, 15))
    assert not pos() and last()["fill"] == 93.0 and last()["note"] == "Closed below its stop loss"


def test_exactly_at_the_stop_is_not_below(go):
    enter(go)
    assert evening(go, 90.0) == 0 and last()["side"] == "BUY"


def test_the_emergency_line_sells_at_once(go):
    enter(go)
    go(80.0, ts(THU, 12))
    assert last()["note"] == "Emergency line hit" and last()["fill"] == 80.0


def test_without_it_every_touch_counts(go):
    enter(go, closing=False)
    go(90.0, ts(THU, 12))
    assert last()["note"] == "Stop loss hit"


def test_the_target_still_sells(go):
    config.update({"ride": False})
    enter(go)
    go(130.0, ts(THU, 12))
    assert last()["note"] == "Target hit"


def test_a_cancelled_sale_waits_for_the_next_close(go):
    enter(go)
    evening(go, 89.0)
    paper.cancel(last()["id"])
    go(88.0, ts(FRI, 10), before=89.0)
    assert pos() and last()["status"] == "CANCELLED"
    evening(go, 88.0, FRI)
    assert last()["status"] == "PENDING"


def test_moving_the_stop_or_switching_off_drops_the_waiting_sale(go):
    enter(go)
    evening(go, 89.0)
    paper.set_exits("ABC", 85.0, 130.0)
    assert last()["status"] == "CANCELLED" and pos()["closing"]
    assert paper.emergency(pos()) == 70.0
    evening(go, 84.0, FRI)
    paper.switch("ABC", "closing", False)
    assert last()["status"] == "CANCELLED"
    go(84.0, ts(MON, 9, 15))
    assert last()["note"] == "Stop loss hit"


def test_an_old_price_from_a_broken_feed_is_no_close(go, monkeypatch):
    enter(go)
    monkeypatch.setattr(feeds, "quotes", lambda *a, **k: {"ABC": Quote(85.0, 99.0, ts(THU, 11).timestamp(), got=ts(THU, 11).timestamp())})
    monkeypatch.setattr(clock, "now", lambda: ts(THU, 16))
    paper.step(lambda s: ITEM)
    assert pos()["judged"] is None and last()["side"] == "BUY"


def test_a_close_nobody_looked_at_is_judged_the_next_morning(go):
    enter(go)
    go(95.0, ts(FRI, 10), before=88.0)
    assert last()["status"] == "PENDING"
    go(96.0, ts(FRI, 10, 1), before=88.0)
    assert not pos() and last()["fill"] == 96.0


def test_closes_before_the_switch_do_not_count(go):
    enter(go, closing=False)
    go(95.0, ts(FRI, 10), before=89.0)
    paper.switch("ABC", "closing", True)
    go(95.0, ts(FRI, 10, 1), before=89.0)
    assert last()["side"] == "BUY" and pos()["closing"]


def test_with_a_trailing_stop_and_an_early_target(go):
    enter(go, trail=True, stop=90.0, target=120.0)
    go(112.0, ts(THU, 11))
    assert pos()["stop"] == 107.0
    go(103.0, ts(THU, 12))
    assert pos()  # below the stop, but the day is not over
    evening(go, 106.0)
    assert last()["note"].startswith("Closed below its trailing stop. ")
    paper.cancel(last()["id"])
    go(121.0, ts(FRI, 10), before=106.0)
    assert pos()["hit"] and pos()["stop"] == 120.0
    evening(go, 119.0, FRI)
    assert last()["note"].startswith("Closed below its stop, after its target was hit early")


def test_what_cannot_wait_for_the_close(go):
    with pytest.raises(paper.OrderError, match="too far away"):
        paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 45.0, 130.0, closing=True)
    paper.place(ITEM, "BUY", 10, "MARKET", None, "MIS", 90.0, 130.0, closing=True)
    go(100.0, ts(THU, 10, 1))
    assert not pos()["closing"]
    with pytest.raises(paper.OrderError, match="keep longer"):
        paper.switch("ABC", "closing", True)
    paper.convert("ABC", True)
    assert pos()["closing"] and paper.emergency(pos()) == 80.0


def test_a_sale_by_hand_says_that_one_is_waiting(go):
    enter(go)
    evening(go, 89.0)
    with pytest.raises(paper.OrderError, match="already waiting"):
        paper.place(ITEM, "SELL", 10, "MARKET", None, "CNC", None, None)


def bars(monkeypatch, *rows):
    days = pd.DatetimeIndex([datetime(*d) for d, *_ in rows])
    f = pd.DataFrame([[*x[1:], 1e6] for x in rows], days, ["open", "high", "low", "close", "volume"], dtype=float)
    monkeypatch.setattr(prices, "load", lambda symbols, *a, **k: {"ABC": f})


@pytest.mark.parametrize("rows, now, note, fill", [
    ([(THU, 100, 101, 88, 89), (FRI, 91, 95, 90, 94)], ts(MON, 8), "Closed below its stop loss while the app was closed", 91.0),
    ([(THU, 100, 101, 95, 99), (FRI, 91, 95, 79, 94)], ts(MON, 8), "Emergency line hit while the app was closed", 80.0),
    ([(THU, 100, 101, 95, 99), (FRI, 91, 95, 85, 92)], ts(MON, 8), None, None),
])
def test_days_while_the_app_was_closed(go, monkeypatch, rows, now, note, fill):
    enter(go)
    bars(monkeypatch, *rows)
    monkeypatch.setattr(clock, "now", lambda: now)
    assert paper.catch_up() == (1 if note else 0)
    assert (last()["note"], last()["fill"]) == (note, fill) if note else pos()["judged"] == ts(FRI, 15, 30).timestamp()


def test_closed_below_on_the_last_day_and_sold_after_the_start(go, monkeypatch):
    enter(go)
    bars(monkeypatch, (THU, 100, 101, 88, 89))
    monkeypatch.setattr(clock, "now", lambda: ts(FRI, 10))
    monkeypatch.setattr(paper.time, "time", lambda: ts(FRI, 10).timestamp())
    assert paper.catch_up() == 0 and last()["status"] == "PENDING"
    go(94.0, ts(FRI, 10, 1), before=89.0)
    assert not pos() and last()["fill"] == 94.0


def test_the_switches_go_through_the_app(go, monkeypatch):
    api = Api()
    monkeypatch.setattr(api, "_lookup", lambda s: ITEM)
    enter(go, closing=False)
    assert api.test_switch("ABC", "trail", True)["ok"] and pos()["trail"] and (pos()["stop"], pos()["target"]) == (90.0, 130.0)
    assert api.test_switch("ABC", "closing", True)["ok"] and pos()["closing"] and pos()["trail"]
    assert api.test_switch("ABC", "trail", False)["ok"] and not pos()["trail"] and pos()["closing"]
    assert not api.test_switch("ABC", "stop", True)["ok"] and not api.test_switch("ABC", "trail", 1)["ok"]


def lists(monkeypatch, fail=False):
    def members(s):
        if fail:
            raise ValueError("no lists")
        return [{"symbol": x} for x in {"large": ["BIG"], "mid": ["MID"], "small": ["ABC", "TINY"], "penny": ["TINY"], "new": ["MID"], "etf": ["GOLD"], "bond": []}[s]]
    monkeypatch.setattr(universe, "members", members)
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": "2026-12-31", "rows": {}})
    monkeypatch.setattr(universe, "_badges", [None, {}])


def test_size_signs(monkeypatch):
    lists(monkeypatch)
    b = universe.badges()
    assert b["BIG"] == {"size": "large", "also": []} and b["TINY"] == {"size": "small", "also": ["penny"]} and b["MID"]["also"] == ["new"] and b["GOLD"]["size"] == "etf"
    assert [universe.swings(s) for s in ("ABC", "TINY", "BIG", "GOLD", "NONE")] == [True, False, False, False, False]
    config.update({"closing_small": False})
    assert not universe.swings("ABC")


def test_no_lists_means_no_signs_and_the_usual_stop(monkeypatch):
    lists(monkeypatch, fail=True)
    assert not universe.swings("ABC") and Api()._badges(["ABC"]) == {}


def test_advice_for_a_dip():
    f = make_panel(days=300, names=3).frame(make_panel(days=300, names=3).symbols[0])
    price = float(f["close"].iloc[-1])
    ask = lambda line: plan.manage(f, price, price * 1.05, 10, price * 1.01, None, {"atr": price * .02, "resistance": []}, 5, 15, line)
    assert ask(None)["extra_sell"] == 0.8 and ask(price * .9)["extra_sell"] == 0.1 and "closing price" in ask(price * .9)["notes"][0] and ask(price * .9)["sell_part"] == 0


def test_the_line():
    assert trailing.line(100, 90, 2) == 80 and trailing.line(100, None, 2) is None and trailing.line(100, 45, 2) is None and trailing.line(100, 105, 2) is None


def test_backtests_wait_for_the_close_as_well():
    p = make_panel(days=420, names=10)
    vote = pd.DataFrame(0.9, p.close.index, p.close.columns)
    touch, close = (backtest.run(p, vote, backtest.Rules(close_line=x, limits=False)) for x in (0.0, 2.0))
    ends = lambda r, why: [t for t in r["trades"] if t["why"] == why]
    c, o, days = p.close, p.open, [d.date().isoformat() for d in p.close.index]
    assert ends(close, "Stop loss") and len(ends(close, "Stop loss")) < len(ends(touch, "Stop loss"))
    for t in ends(close, "Stop loss"):
        k = days.index(t["closed"])
        assert t["exit"] == pytest.approx(o[t["symbol"]].iloc[k] * .999, abs=.01) and c[t["symbol"]].iloc[k - 1] < t["entry"]
    assert np.isfinite(close["values"]).all()


def test_the_app_hands_the_choice_to_the_backtest(monkeypatch):
    seen = []
    monkeypatch.setattr(scanner.job, "start", lambda name, work: work())
    monkeypatch.setattr(scanner, "run_backtest", lambda segment, count, sector, rules, years: seen.append(rules))
    for closing in (True, False):
        assert Api().backtest("small", 20, "", {"closing": closing})["ok"]
    assert seen[0]["close_line"] == 2.0 and "close_line" not in seen[1]


def test_a_share_opened_from_search_knows_its_usual_stop(monkeypatch):
    lists(monkeypatch)
    api = Api()
    monkeypatch.setattr(api, "_search_book", lambda: [{"symbol": s, "name": s, "kind": "equity", "price": 100.0, "segment": "x"} for s in ("ABC", "BIG")])
    monkeypatch.setattr(prices, "load", lambda *a, **k: {})
    assert [api.preview(s)["data"]["row"]["closing"] for s in ("ABC", "BIG")] == [True, False]

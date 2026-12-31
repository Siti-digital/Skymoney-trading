"""The whole engine follows the mood: same-day trading in Intraday, months in Longterm."""

from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_automation import MONDAY, TUESDAY, account, approved, lookup, moment, pick, saved, send, status, world, z  # noqa: F401
from test_bot import clean, desk, told  # noqa: F401
from test_ranges import short_panel
from test_scorecard import promise

from skymoney import bot, config, daytest, db, scanner, scorecard
from skymoney.analysis import ensemble, plan, strategies
from skymoney.api import Api
from skymoney.automation import execution, proposals, research, runner, store
from skymoney.backtest import Rules
from skymoney.broker import guard, kite, paper
from skymoney.data import bars, prices


@pytest.fixture
def intraday():
    config.update({"mood": "intraday"})


# ---------- the repairs ----------

def test_weights_do_not_jump_from_one_evening_to_the_next():
    ic = np.random.default_rng(3).normal(0.02, 0.15, 700)
    ic = pd.Series(ic).rolling(10).mean().to_numpy()  # neighbours share nine of their ten days
    t = [ensemble._track_record(ic, n) for n in range(640, 700)]
    assert np.abs(np.diff(t)).max() < 0.2 and ensemble._track_record(ic[:80], 80) == 0.0


def test_many_shares_on_one_day_are_not_many_proofs():
    few, many = (ensemble.calibrate(p, ensemble.build(p), 0.0) for p in (make_panel(500, 30), make_panel(1400, 30)))
    assert np.abs(few.lead).max() < 0.02 and few.pack()["lead"] == few.lead.tolist()
    # A rise that all shares share is no lead for any of them.
    p = make_panel(700, 20, drift=0.004)
    assert abs(ensemble.calibrate(p, ensemble.build(p), 0.0).lead.mean()) < 0.004


def test_pure_luck_seldom_looks_like_a_return_to_fair():
    rng = np.random.default_rng(5)
    c = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, .02, (700, 30)), axis=0)), pd.bdate_range("2023-01-02", periods=700), [f"R{i}" for i in range(30)])
    p = prices.Panel(c, c * 1.01, c * .99, c, c * 0 + 1e6, c.mean(axis=1))
    assert (strategies.stat_arb(p).iloc[200:].abs() > 1e-9).to_numpy().mean() < 0.2


def test_a_busy_opening_is_no_signal():
    items = [{"symbol": f"S{i}"} for i in range(8)]
    p = short_panel(items, 15, 25)
    first = p.volume.index.hour * 60 + p.volume.index.minute == 555
    p.volume = p.volume * np.where(first, 5.0, 1.0)[:, None]
    p.busy, p.swing = bars._usual(p.volume), bars._usual(np.log(p.close).diff().abs())
    late = p.busy.index >= p.busy.index[25 * 30]
    assert p.busy[late & first].mean() > 3 and p.busy[late & ~first].mean() < 1.1
    assert strategies.busy_volume(p)[late & first].mean().mean() == pytest.approx(strategies.busy_volume(p)[late & ~first].mean().mean(), rel=0.2)
    assert p.busy.iloc[:25 * 5].eq(1).all()  # nothing is usual yet


def test_a_same_day_plan_never_sleeps_on_a_gap():
    n = 300
    c = 100 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, .03, n)))  # all of it happens overnight
    f = pd.DataFrame({"open": c, "high": c * 1.002, "low": c * .998, "close": c, "volume": 1e6}, pd.bdate_range("2025-01-01", periods=n))
    sim = plan._same_day(f, 0.0, 1)
    assert sim["high"].shape == (plan.PATHS, 1) and sim["low"].min() > 0.99 and sim["high"].max() < 1.01
    assert plan._futures(f, 1, 0.0, 1)["close"][:, 0].std() > 0.02


# ---------- the scorecard ----------

def quarter(path, day="2026-01-06", high=None, low=None, start="09:15"):
    index = pd.date_range(f"{day} {start}", periods=len(path), freq="15min")
    before = pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0}, index=[pd.Timestamp("2026-01-05 15:15")])
    c = np.array(path, float)
    f = pd.DataFrame({"open": c, "high": c, "low": c, "close": c}, index)
    for k, v in (high or {}).items():
        f.iloc[k, 1] = v
    for k, v in (low or {}).items():
        f.iloc[k, 2] = v
    return pd.concat([before, f])


INDEX = quarter([100] * 25)


@pytest.mark.parametrize("f, way, result", [
    (quarter([100] * 25, high={5: 103}), "target", 1.6),
    (quarter([100] * 25, high={5: 103}, low={5: 98}), "stop", -1.4),  # both in one candle: the stop counts
    (quarter([100] * 23 + [101] * 2), "time", -0.4 + 0.0),  # the last candle that counts is the one of 3:00 pm
    (quarter([103] * 25), "missed", None)])
def test_a_same_day_promise_is_over_by_a_quarter_past_three(f, way, result):
    out = scorecard.follow_day(promise(stop=99, target=102, days=1, view="1D"), f, INDEX)
    assert out["status"] == way and out["ended"] == "2026-01-06"
    assert out["result"] == (pytest.approx(result, abs=1.01) if way == "time" else result)


def test_a_same_day_promise_waits_for_its_day_to_end():
    running = quarter([100] * 10)
    assert scorecard.follow_day(promise(stop=99, target=102, days=1, view="1D"), running, running)["status"] == "open"


def test_early_losers_do_not_judge_the_engine():
    lost = [promise(id=i, ev=2.0, status="stop", ended="2026-01-06", result=-9.0 - i % 3, nifty_result=0.0, path={"2026-01-06": -9.0}, full=False) for i in range(50)]
    out = scorecard.judge(lost)
    assert out["done"] == 50 and out["judged"] == 0 and not out["short"]
    assert scorecard.judge([x | {"full": True} for x in lost])["short"]
    fell = [x | {"full": True, "result": -9.0 - i % 3, "nifty_result": -12.0} for i, x in enumerate(lost)]  # the whole market did
    assert not scorecard.judge(fell)["short"]


def test_each_mood_has_its_own_scorecard(intraday):
    p = make_panel(days=60)
    made = {"stop": 1.0, "target": 1e6, "max_days": 1, "p_target": .5, "p_stop": .2, "ev_pct": -.1}
    rows = [{"symbol": "S1", "name": "S1", "top": 1, "usual": "1D", "exact": None, "plan": made, "price": 1.0}]
    assert scorecard.record("large", rows, p, .003, "1D") == 1 and scorecard.record("large", rows, p, .003) == 1
    assert scorecard.view()["all"]["made"] == 1 and scorecard.view()["pause"] == 15 and scorecard.view("6M")["pause"] == 30


# ---------- the backtest ----------

def table(names=10):
    """15-minute candles, and daily ones that end in the same prices."""
    p = short_panel([{"symbol": f"S{i}"} for i in range(names)], 15, 25)
    day, how = p.close.index.normalize(), {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    new, old = {k: getattr(p, k).groupby(day).agg(v) for k, v in how.items()}, make_panel(days=440, names=names, seed=8)
    k = new["open"].iloc[0] / old.close.iloc[-1]
    dates = pd.bdate_range(end=new["close"].index[0] - pd.Timedelta(days=1), periods=440)
    parts = {f: pd.concat([(getattr(old, f) * (1 if f == "volume" else k)).set_axis(dates), new[f]]) for f in how}
    return p, prices.Panel(**parts, index=parts["close"].mean(axis=1))


def test_the_intraday_backtest_ends_every_trade_the_same_day():
    p, daily = table()
    rules = Rules(enter=.5, exits="intraday", futures=500)
    out = daytest.lab(p, daily, ensemble.build(p, ahead=25), rules)
    assert out["days"] == 60 - 1 - daytest.WARM and out["stats"]["trades"] > 0 and len(out["lab"]) == 20
    assert all("09:30" <= t["at"] <= "15:00" for t in out["trades"]) and out["stress_stats"]["total"] < out["stats"]["total"]
    per_day = pd.Series([t["day"] for t in out["trades"]]).value_counts()
    assert per_day.max() <= rules.max_positions and out["paying_stats"]["trades"] <= out["stats"]["trades"]


def test_the_plans_of_the_backtest_know_nothing_of_the_day():
    p, daily = table()
    plans = []
    for spoil in (1.0, 3.0):
        q = prices.Panel(*(getattr(daily, k).copy() for k in prices.FIELDS), daily.index)
        d = daytest.Days(p, q, ensemble.build(p, ahead=25), Rules(futures=500))
        for k in ("open", "high", "low", "close"):
            getattr(q, k).loc[d.days[20][0]:] *= spoil
        plans.append(d.plan(20, 3))
    assert plans[0] and plans[0] == plans[1]


def test_the_backtest_page_follows_the_mood(monkeypatch, intraday):
    ran = []
    monkeypatch.setattr(scanner, "run_day_backtest", lambda *a: ran.append("day"))
    monkeypatch.setattr(scanner, "run_backtest", lambda *a: ran.append("long"))
    monkeypatch.setattr(scanner.job, "start", lambda kind, work: work() or 1)
    api = Api()
    assert api.backtest("mid", 50, "", {"enter": .6, "exits": "6M", "max_days": 30})["ok"]
    config.update({"mood": "long"})
    assert api.backtest("mid", 50, "", {"enter": .6})["ok"] and ran == ["day", "long"]


# ---------- the live bot ----------

def signals():
    return db.one("SELECT signal, view, call FROM bot_watch WHERE symbol='S1'")


def test_the_bot_keeps_the_words_of_each_mood(desk):  # noqa: F811
    desk["candle"](80, "BUY")
    before = signals()
    bot._switch("1D")
    assert before["signal"] == "BUY" and signals()["signal"] == "" and signals()["call"] is None
    bot._switch("6M")
    assert signals() == before


def test_a_same_day_buy_of_the_bot_ends_that_day(world):  # noqa: F811
    call = {"at": moment("2026-01-06", 10).timestamp(), "days": 1}
    at = {"stop": 99.0, "target": 102.0, "price": 100.0}
    seen = lambda f, hour, minute=0: bot.reached_today(f, call, at, moment("2026-01-06", hour, minute))  # noqa: E731
    assert seen(quarter([100] * 25), 14) == ("", 0.0) and seen(quarter([100] * 25), 15, 15) == ("time", 100.0)
    assert seen(quarter([100] * 25, low={1: 90}), 14) == ("", 0.0)  # it fell before the Buy
    assert seen(quarter([100] * 25, low={9: 98}, high={9: 103}), 14) == ("stop", 99.0) and seen(quarter([100] * 25, high={9: 103}), 14) == ("target", 102.0)


# ---------- the automation ----------

DAY = {"product": "MIS", "period": "1D", "ev_pct": 0.4, "stop": 98.0, "target": 103.0}


def test_same_day_trades_for_real_money_must_pay(world, intraday):  # noqa: F811
    loses = pick(**DAY | {"ev_pct": -0.2})
    assert proposals.fit("test", [loses], account())[0] and "expected to lose" in proposals.fit("power", [loses], account())[1][0]["why"]
    assert proposals.fit("power", [pick(**DAY)], account())[0][0]["product"] == "MIS"
    assert "already" in proposals.fit("test", [pick(**DAY)], account() | {"day": ["ABC"]})[1][0]["why"]


def test_an_approval_covers_the_kind_of_trade(world):  # noqa: F811
    plan_ = approved(**DAY)
    with db.tx() as c:
        c.execute("UPDATE auto_plans SET body=replace(body, '\"MIS\"', '\"CNC\"') WHERE id=?", (plan_,))
    send(world)
    assert status(plan_) != "sent" and not db.rows("SELECT * FROM orders")


def test_a_same_day_trade_is_dropped_after_two(world, intraday):  # noqa: F811
    assert proposals.until() == "14:00" and proposals.expiry(TUESDAY, {"product": "MIS"}) == moment(TUESDAY, 14).timestamp()
    config.update({"mood": "long"})
    assert proposals.until() == config.get("auto_until")


def test_a_test_trade_is_followed_to_its_end(world, intraday):  # noqa: F811
    config.update({"ride": False})
    plan_ = approved(**DAY)
    assert send(world) == 1
    world.now += timedelta(minutes=1)
    paper.step(lookup)
    world.follow()
    assert status(plan_) == "done" and paper.positions()[0]["product"] == "MIS"
    execution.close_day(lookup, world.tell, world.now)
    assert status(plan_) == "done"
    world.price["ABC"] = 104.0
    world.now += timedelta(minutes=5)
    paper.step(lookup)
    execution.close_day(lookup, world.tell, world.now)
    assert status(plan_) == "closed" and "Result after costs" in store.get(plan_)["note"] and not paper.positions()


@pytest.fixture
def held(z, world, intraday, monkeypatch):  # noqa: F811
    """A real same-day trade that was bought and has its stop loss at Zerodha."""
    clock_ = [0.0]
    monkeypatch.setattr(execution.time, "monotonic", lambda: clock_[0])
    plan_ = approved("power", **DAY)
    clock_[0] = 1000.0
    send(world)
    clock_[0] += 30
    world.go()
    o, = z.book
    assert o["product"] == "MIS"
    z.fill(o["order_id"])
    guard.protect_filled()
    clock_[0] += 60
    world.follow()
    assert status(plan_) == "done" and z.book[1]["order_type"] == "SL"

    def look(minutes=1):
        clock_[0] += 60 * minutes
        world.now += timedelta(minutes=minutes)
        execution.close_day(lookup, world.tell, world.now)
    world.look, world.plan = look, plan_
    return world


def sales(z):  # noqa: F811
    return [o for o in z.book if o["transaction_type"] == "SELL" and o["order_type"] != "SL"]


def test_a_real_trade_is_sold_at_its_target_and_its_stop_goes(held, z):  # noqa: F811
    held.look()
    assert not sales(z)
    held.price["ABC"] = 103.5
    held.look()
    o, = sales(z)
    assert (o["quantity"], o["product"], o["order_type"], o["tag"]) == (10, "MIS", "LIMIT", guard.EXIT_TAG) and o["price"] >= 102
    z.fill(o["order_id"])
    held.look()
    guard.protect_filled()
    assert status(held.plan) == "closed" and not z.live and z.open == 0 and len(sales(z)) == 1


def test_a_real_trade_is_sold_before_the_day_ends(held, z):  # noqa: F811
    held.now = moment(TUESDAY, 15, 9)
    held.look()
    o, = sales(z)
    held.look()  # not filled: taken back, then sent again
    assert z[o["order_id"]]["status"] == "CANCELLED"
    held.look()
    assert len(sales(z)) == 2 and sum(q for side, q in z.live.values() if side == "SELL") == 20  # the stop still waits until it has sold


def test_the_stop_at_zerodha_ends_it_too(held, z):  # noqa: F811
    z.fill(z.book[1]["order_id"])
    held.look()
    assert status(held.plan) == "closed" and not sales(z)


def test_shares_you_bought_yourself_are_left_to_you(held, z):  # noqa: F811
    z.book.append({"order_id": "MINE", "tradingsymbol": "ABC", "transaction_type": "BUY", "product": "MIS", "order_type": "LIMIT", "quantity": 7, "filled_quantity": 0, "status": "OPEN", "variety": "regular", "average_price": 0})
    z.fill("MINE")
    held.price["ABC"] = 103.5
    held.look()
    o, = sales(z)
    assert o["quantity"] == 10 and z.open == 17
    z.fill(o["order_id"])
    held.look(5)
    assert status(held.plan) == "closed" and len(sales(z)) == 1 and z.open == 7


def test_without_the_switch_you_are_told_to_sell(held, z):  # noqa: F811
    execution.allow(False)
    held.price["ABC"] = 103.5
    held.look()
    held.look()
    told_ = [x for x in held.said if "yourself now" in x]
    assert not sales(z) and len(told_) == 1 and "10 for the same day" in told_[0]
    held.now = moment(TUESDAY, 15, 9)
    execution.allow(True)
    held.look()  # with the switch back on, the end of the day is still kept
    assert len(sales(z)) == 1


def test_an_unclear_sale_is_never_repeated(held, z, monkeypatch):  # noqa: F811
    z.timeout = True
    held.price["ABC"] = 103.5
    held.look()
    z.timeout = False
    held.now = moment(TUESDAY, 15, 9)
    held.look()
    held.look()
    assert len(sales(z)) == 1 and any("no clear answer" in x for x in held.said)


def test_a_sale_that_is_refused_is_tried_three_times(held, z):  # noqa: F811
    z.down = True
    held.now = moment(TUESDAY, 15, 9)
    for _ in range(4):
        held.look()
    assert not sales(z) and sum("yourself now" in x for x in held.said) == 1 and z.open == 10


def test_a_switch_takes_back_what_was_not_sent(world):  # noqa: F811
    long, api = approved(), Api()
    assert api.save_settings({"mood": "intraday"})["ok"] and status(long) == store.WITHDRAWN
    send(world)
    assert not db.rows("SELECT * FROM orders")
    day = saved(**DAY)  # the same share may come again, in the new mood
    assert day == long and status(day) == "waiting"
    api.save_settings({"mood": "long"})
    assert status(day) == store.WITHDRAWN


def test_a_switch_calls_for_new_research(world, intraday):  # noqa: F811
    world.now = moment(MONDAY, 22)
    store.begin(TUESDAY, "research")
    store.end(TUESDAY, "research", "done", body={"view": "1D"})
    assert not runner.research_due(world.now)
    config.update({"mood": "long"})
    assert runner.research_due(world.now) == TUESDAY


def test_research_of_the_other_mood_suggests_nothing(world, intraday, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner, "_for", lambda *a: pytest.fail("suggested in the wrong mood"))
    runner._suggest(TUESDAY, {"view": "6M", "picks": [pick()]}, ("test",))


def test_the_night_plan_is_the_one_out_by_three(world):  # noqa: F811
    day, long = {"style": "intraday", "ev_pct": -.2}, {"style": "positional", "ev_pct": 2}
    assert research.plan_of({"view": "1D", "plan": day, "usual": "1D", "exact": long}) is day
    assert research.plan_of({"view": "1D", "plan": long, "usual": None, "exact": None}) is None
    assert research.plan_of({"plan": day, "usual": "6M", "exact": long}) is long


def test_leaving_warns_about_an_open_same_day_trade(held, monkeypatch):
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    assert "3:10 pm only while it runs" in Api()._unfinished()

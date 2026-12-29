"""The automation, against a make-believe market, clock and Zerodha.

Research at night, your answer, and approved trades the next morning. Most tests here are
a way a trade could be sent that you did not approve, or sent twice.
"""

import json
import sqlite3
import time
import types
from datetime import date, datetime

import pytest
from test_real_order_safety import FakeZerodha

from skymoney import brain, clock, config, db, desktop, scanner
from skymoney.api import Api
from skymoney.automation import accounts, execution, market_days, proposals, research, runner, store
from skymoney.broker import guard, kite, paper
from skymoney.data import feeds, universe
from skymoney.data.feeds import Quote

MONDAY, TUESDAY = "2026-12-28", "2026-12-29"


def moment(day, hour, minute=0):
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), clock.IST).replace(hour=hour, minute=minute)


def pick(symbol="ABC", **kw):
    return {"symbol": symbol, "side": "BUY", "name": f"{symbol} Ltd", "sector": "IT", "segment": "large", "price": 100.0, "atr": 2.0, "entry_low": 99.0, "entry_high": 101.0, "stop": 90.0, "target": 130.0,
            "period": "6M", "p_target": 0.4, "ev_pct": 3.0, "turnover": 1e9, "reasons": [], "risks": [], "ai": {"status": "done"}} | kw


@pytest.fixture
def world(monkeypatch):
    """Tuesday 10:00, with ABC and XYZ trading at 100 and a normal order book."""
    w = types.SimpleNamespace(now=moment(TUESDAY, 10), price={}, book=True, realtime=True, said=[], pushed=[])

    def quote(symbol):
        p, at = w.price.get(symbol, 100.0), w.now.timestamp()
        depth = ([[p - 0.05, 5000]], [[p, 5000]]) if w.book else ([], [])
        return Quote(p, 100.0, at, 1e6, *depth, book_ts=at, got=at)
    monkeypatch.setattr(clock, "now", lambda: w.now)
    monkeypatch.setattr(time, "time", lambda: w.now.timestamp())
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {i["symbol"]: quote(i["symbol"]) for i in items})
    monkeypatch.setattr(feeds, "active", lambda: types.SimpleNamespace(realtime=w.realtime, name="upstox", short="Upstox"))
    monkeypatch.setattr(accounts, "sectors", dict)
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": MONDAY, "rows": {}})
    monkeypatch.setattr(universe, "listed_equities", lambda: {s: {"name": s, "isin": "", "listed": "03-JAN-2005"} for s in ("ABC", "XYZ", "A", "B", "C", "D", "E", "F", "G", "H")})
    monkeypatch.setattr(desktop, "WINDOWS", False)
    monkeypatch.setattr(market_days, "refresh", lambda: True)
    monkeypatch.setattr(runner, "_push", lambda title, text: w.pushed.append(title))
    monkeypatch.setattr(runner, "_lookup", lookup)
    monkeypatch.setattr(runner, "_recovered", True)
    monkeypatch.setattr(execution, "_allowed", -1)
    monkeypatch.setattr(execution, "_asked", -1e9)
    execution._rest.clear()
    execution._seen.clear()
    config.update({"auto_on": True, "auto_mode": "test"})
    paper.reset()
    w.tell = lambda title, text, tone="info": w.said.append(f"{title} | {text}")
    w.go = lambda: execution.pass_over(lookup, w.tell, w.now)
    w.follow = lambda last=False: execution.follow(lookup, w.tell, last)
    return w


def lookup(symbol):
    return {"symbol": symbol, "name": f"{symbol} Ltd", "isin": f"IN{symbol}", "sector": "", "kind": "equity", "series": "EQ", "close": 100.0, "turnover": 1e9}


def saved(mode="test", session=TUESDAY, qty=10, **kw):
    body = {**pick(**kw), "qty": qty}
    return store.propose(session, mode, body, proposals.expiry(session))[0]


def approved(*a, **kw):
    plan = saved(*a, **kw)
    store.approve(plan, store.get(plan)["version"])
    return plan


def status(plan):
    return store.get(plan)["status"]


def send(w):
    """The first look only watches the order book, the second may send."""
    w.go()
    return w.go()


@pytest.fixture
def z(world, monkeypatch):
    """POWER on, with real orders allowed and a make-believe Zerodha."""
    fake = FakeZerodha()
    monkeypatch.setattr(kite, "_call", fake.call)
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    monkeypatch.setattr(kite, "instruments", lambda: {s: {"tick": 0.05, "token": 1, "lot": 1} for s in ("ABC", "XYZ")})
    monkeypatch.setattr(guard, "_first_pass", False)
    config.update({"auto_mode": "both"})
    guard.set_power(True, "POWER")
    execution.allow(True)
    yield fake
    guard.set_power(False)


# ---------- when ----------

def test_research_starts_at_the_chosen_time_for_the_next_trading_day(world):
    assert runner.research_due(moment(MONDAY, 20, 59)) is None
    assert runner.research_due(moment(MONDAY, 21)) == TUESDAY
    config.update({"auto_time": "19:30"})
    assert runner.research_due(moment(MONDAY, 19, 30)) == TUESDAY


def test_weekends_and_holidays_are_not_trading_days(world):
    assert market_days.next_session(moment("2027-01-22", 21)) == date(2027, 1, 25)  # Friday to Monday
    assert market_days.next_session(moment("2027-01-25", 21)) == date(2027, 1, 27)  # the 26th is Republic Day
    assert not market_days.is_session(date(2027, 1, 26)) and not market_days.is_session(date(2027, 1, 24))
    assert runner.research_due(moment("2027-01-26", 21)) == "2027-01-27"  # Monday's research was missed
    world.now = moment("2027-01-26", 10)
    plan = approved(session="2027-01-26")
    assert send(world) == 0 and status(plan) == "approved"


def test_the_holiday_list_is_read_with_care(world):
    evening = {"exchange": "NSE", "start_time": moment("2027-10-29", 18).timestamp() * 1000, "end_time": moment("2027-10-29", 19).timestamp() * 1000}
    usual = {**evening, "start_time": moment("2027-10-29", 9, 15).timestamp() * 1000, "end_time": moment("2027-10-29", 15, 30).timestamp() * 1000}
    assert market_days._closed({"holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["NSE", "BSE"]})
    assert market_days._closed({"holiday_type": "TRADING_HOLIDAY", "closed_exchanges": [], "open_exchanges": [evening]})  # Muhurat
    assert not market_days._closed({"holiday_type": "SPECIAL_TIMING", "closed_exchanges": [], "open_exchanges": [usual]})
    assert not market_days._closed({"holiday_type": "SETTLEMENT_HOLIDAY", "closed_exchanges": ["NSE"]})
    assert not market_days._closed({"holiday_type": "TRADING_HOLIDAY", "closed_exchanges": ["MCX"], "open_exchanges": []})


def test_a_missed_run_is_made_up_for_until_the_market_opens(world):
    assert runner.research_due(moment(TUESDAY, 8)) == TUESDAY
    assert runner.research_due(moment(TUESDAY, 9, 15)) is None  # too late for today, too early for tomorrow
    store.begin(TUESDAY, "research")  # the computer went off in the middle
    assert runner.research_due(moment(TUESDAY, 8)) == TUESDAY
    store.end(TUESDAY, "research", "done")
    assert runner.research_due(moment(TUESDAY, 8)) is None
    store.end(TUESDAY, "research", "stopped")
    assert runner.research_due(moment(TUESDAY, 8)) is None  # you stopped it, so it stays stopped


def test_a_failed_run_is_tried_three_times_and_then_rings(world, monkeypatch):
    monkeypatch.setattr(research, "study", lambda session: 1 / 0)
    world.now = moment(MONDAY, 21)
    for n in range(3):
        assert runner.research_due(world.now) == TUESDAY
        with pytest.raises(ZeroDivisionError):
            runner._work(TUESDAY)
        assert bool(store.bell()) == (n == 2)
        world.now = world.now.replace(minute=world.now.minute + 11)
    assert runner.research_due(world.now) is None and "failed" in store.bell()[0]["title"]


def test_research_waits_for_the_prices_of_the_day(world, monkeypatch):
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": "2026-12-24", "rows": {}})
    monkeypatch.setattr(scanner.job, "stopping", False)
    world.now = moment(MONDAY, 21)
    runner._work(TUESDAY)
    assert store.run(TUESDAY, "research")["status"] == "waiting" and not store.plans()
    runner._work(TUESDAY)
    assert len(store.bell()) == 1  # said once
    world.now = moment(MONDAY, 21, 21)
    assert runner.research_due(world.now) == TUESDAY


# ---------- what qualifies ----------

def row(**kw):
    p = {"style": "6M", "entry": 100.0, "stop": 90.0, "target": 130.0, "rr": 3.0, "ev_pct": 3.0, "p_target": 0.4, "p_stop": 0.3, "gain_pct": 30, "risk_pct": 10, "max_days": 126, "label": "6 months"}
    return {"symbol": "ABC", "name": "ABC Ltd", "sector": "IT", "action": "BUY", "top": 1, "health": "Strong", "health_score": 80, "turnover": 1e9, "usual": "6M", "exact": p, "plan": p, "price": 100.0, "atr_pct": 2.0, "buy": 80, "sell": 20, "kind": "equity", "bars": 500, "view": "6M", "same_day": True, "lock": {"why": ""}, "premium": None,
            "strength": 80, "warnings": [], "news": {"word": "Good"}, "hit": 60, "base": 50} | kw


def test_a_high_buy_vote_does_not_make_up_for_a_weak_business(world):
    assert research.screen(row()) == []
    for bad in ({"health": "Weak", "health_score": 80}, {"health": "Unknown", "health_score": None}, {"health": "Average", "health_score": 40}, {"health": "Strong", "health_score": None}):
        assert research.screen(row(buy=99, **bad))
    assert research.screen(row(top=None)) == []  # checked first, picked after
    assert research.screen(row(turnover=1e6)) and research.screen(row(action="WATCH"))
    assert research.screen(row(exact={**row()["exact"], "ev_pct": -1.0}))


def test_the_ai_can_only_comment(world, monkeypatch):
    monkeypatch.setattr(scanner, "opinion", lambda r, s: {"summary": "Fine", "for": [], "against": [], "news_tone": "good", "model": "m", "stop": 1.0, "target": 999.0, "buy": 99, "qty": 5000})
    said = research.comment(row(), None, "")
    assert said["status"] == "done" and not {"stop", "target", "buy", "qty"} & set(said)
    for fault in (brain.BrainError("Unreadable answer"), KeyError("summary"), ValueError()):
        def broken(r, s, fault=fault):
            raise fault
        monkeypatch.setattr(scanner, "opinion", broken)
        assert research.comment(row(), None, "")["status"] == "incomplete"
    assert research.comment(row(), None, "The AI did not start") == {"status": "incomplete", "why": "The AI did not start"}


def test_the_price_range_keeps_the_reward_worth_the_risk(world):
    low, high = research.entry_range(row()["exact"], 100.0, 4.0)
    assert 90 < low < 100 < high <= 102.0
    tight = {**row()["exact"], "target": 112.0}
    assert research.entry_range(tight, 100.0, 4.0)[1] <= 100.6 + 0.01
    same_day = {"style": "intraday", "stop": 98.0, "target": 102.0}  # hardly more is paid than the reward is worth
    assert research.entry_range(same_day, 100.0, 4.0)[1] <= 100.2 + 0.01


def account(cash=100_000.0, held=(), waiting=(), total=None):
    held = [{"symbol": s, "name": s, "qty": 10, "sellable": 10, "avg": 100.0, "price": 100.0, "sector": "IT", "kind": "equity", "stop": None, "target": None, "plan": None} for s in held]
    return {"cash": cash, "total": total or cash + 1000 * len(held), "held": held, "waiting": list(waiting)}


def test_trades_stay_inside_every_limit(world):
    names = [pick(s, sector=f"T{n}") for n, s in enumerate("CDEFGH")]
    out, left = proposals.fit("test", names, account())
    assert len(out) == 3 and "3 new trades" in left[0]["why"]
    assert all(x["value"] <= 15_000 and x["at_risk"] <= 1000 for x in out)  # 15% of the account, 1% at risk
    assert proposals.fit("test", names[:1], account(held=["C"]))[1][0]["why"] == "You already hold it"
    assert "already being traded" in proposals.fit("test", names[:1], account(waiting=["C"]))[1][0]["why"]
    config.update({"auto_max_sector": 1})
    assert len(proposals.fit("test", [pick("A"), pick("B")], account())[0]) == 1
    config.update({"max_open_positions": 2})
    assert not proposals.fit("test", names, account(held=["H1", "H2"]))[0]
    config.update({"max_open_positions": 10, "power_max_order": 5000.0})
    assert proposals.fit("power", names[:1], account())[0][0]["qty"] == 49  # 5,000 rupees at 101 each
    config.update({"power_max_order": 500.0})
    out, left = proposals.fit("power", names[:1], account())
    assert not out and "Too small to be worth it" in left[0]["why"]  # the demat fee alone would take 4%
    assert not proposals.fit("test", names[:1], account(cash=50.0, total=100_000))[0]
    config.update({"auto_max_exposure": 10.0})
    assert not proposals.fit("test", names[:1], account(cash=50_000, total=100_000))[0]


def test_costs_are_counted_for_the_size_that_is_really_traded(world):
    whole = proposals.fit("test", [pick()], account(cash=1_000_000.0))[0][0]
    assert whole["ev_real"] >= whole["ev_pct"] and whole["cost"]["pct"] < 0.5
    small = proposals.fit("test", [pick()], account(cash=30_000.0))[0][0]  # 1% at risk is 27 shares
    assert small["ev_real"] < small["ev_pct"] and small["cost"]["rupees"] > 0
    out, left = proposals.fit("test", [pick(ev_pct=0.05)], account(cash=30_000.0))
    assert not out and "costs take" in left[0]["why"]  # it only paid for a trade of 50,000
    assert "Too small" in proposals.fit("test", [pick()], account(cash=7_000.0))[1][0]["why"]


def test_only_shares_you_hold_are_ever_sold(world):
    review = [{"symbol": "ABC", "name": "ABC", "price": 100.0, "verdict": "sell", "why": "Buy votes fell"}, {"symbol": "XYZ", "name": "XYZ", "price": 100.0, "verdict": "sell", "why": "x"}, {"symbol": "K", "name": "K", "price": 1.0, "verdict": "keep", "why": "x"}]
    out = proposals.sales(review, account(held=["ABC", "K"]))
    assert [(x["symbol"], x["side"], x["qty"]) for x in out] == [("ABC", "SELL", 10)]
    assert not proposals.sales(review, account(held=["ABC"], waiting=["ABC"]))


def test_an_account_with_less_than_2000_rupees_is_left_alone(world, monkeypatch):
    monkeypatch.setattr(accounts, "read", lambda mode, look: account(cash=1_999.0))
    assert runner._for(TUESDAY, "test", [pick()])[0] == 0
    assert store.run(TUESDAY, "plans:test")["status"] == "skipped" and not store.plans()
    monkeypatch.setattr(accounts, "read", lambda mode, look: account(cash=3_500.0, total=50_000.0))
    assert runner._for(TUESDAY, "test", [pick()])[0] == 1


def test_real_trades_wait_for_the_sign_in(world, monkeypatch):
    config.update({"auto_mode": "both"})
    world.now = moment(MONDAY, 21)
    monkeypatch.setattr(kite, "connected", lambda *a: False)
    found = {"picks": [pick()], "analysed": 500, "buys": 90, "qualified": 1, "problems": []}
    store.end(TUESDAY, "research", "done", "", found)
    runner._suggest(TUESDAY, found, proposals.modes())
    assert [p["mode"] for p in store.plans()] == ["test"] and "sign in to Zerodha" in store.bell()[0]["text"]
    assert world.pushed == ["1 trade to review for Tuesday 29 December"]
    world.now = moment(MONDAY, 21, 5)
    assert runner._late_half(world.now) is None
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    assert runner._late_half(world.now) == TUESDAY


# ---------- your answer ----------

def test_an_approval_survives_a_restart(world):
    plan = approved()
    db.close()
    assert status(plan) == "approved"
    send(world)
    assert status(plan) == "sent"


def test_nothing_happens_without_your_approval(world):
    waiting, turned_down = saved(), saved(symbol="XYZ")
    store.reject(turned_down)
    assert send(world) == 0 and not db.rows("SELECT * FROM orders")
    with pytest.raises(store.PlanError):
        store.approve(turned_down, 1)
    assert store.propose(TUESDAY, "test", {**pick("XYZ"), "qty": 99}, proposals.expiry(TUESDAY)) == (turned_down, "kept")
    assert (status(waiting), status(turned_down)) == ("waiting", "rejected")


def test_a_changed_trade_needs_a_new_approval(world):
    plan = approved()
    assert store.propose(TUESDAY, "test", {**pick(), "qty": 10}, proposals.expiry(TUESDAY))[1] == "same" and status(plan) == "approved"
    assert store.propose(TUESDAY, "test", {**pick(), "qty": 11}, proposals.expiry(TUESDAY)) == (plan, "changed")
    assert status(plan) == "waiting" and send(world) == 0
    with pytest.raises(store.PlanError, match="changed"):
        store.approve(plan, 1)
    store.approve(plan, 2)
    assert send(world) == 1


def test_a_trade_altered_behind_your_back_is_never_sent(world):
    plan = approved()
    with db.tx() as c:
        c.execute("UPDATE auto_plans SET body=? WHERE id=?", (json.dumps({**pick(), "qty": 9999}), plan))
    assert store.claim(plan) is None
    assert send(world) == 0 and status(plan) == "skipped" and not db.rows("SELECT * FROM orders")


def test_an_expired_trade_cannot_be_approved_or_sent(world):
    late, never = approved(), saved(symbol="XYZ")
    world.now = moment(TUESDAY, 15, 1)
    assert store.claim(late) is None and world.go() == 0
    with pytest.raises(store.PlanError, match="expired"):
        store.approve(never, 1)
    assert [p["id"] for p in store.expire()] == [late]
    assert (status(late), status(never)) == ("skipped", "expired")


def test_the_log_cannot_be_rewritten(world):
    plan = approved()
    for sql in ("DELETE FROM auto_log", "UPDATE auto_log SET event='nothing'"):
        with pytest.raises(sqlite3.DatabaseError), db.tx() as c:
            c.execute(sql)
    assert [h["event"] for h in store.history(plan)] == ["suggested", "approved"]


# ---------- the morning, with TEST money ----------

def test_an_approved_trade_is_bought_with_its_stop_and_target(world):
    plan = approved()
    assert send(world) == 1 and send(world) == 0
    o, = db.rows("SELECT * FROM orders")
    assert (o["side"], o["qty"], o["type"], o["stop"], o["target"], o["price"] <= 101.0) == ("BUY", 10, "LIMIT", 90.0, 130.0, True)
    world.now = moment(TUESDAY, 10, 1)
    paper.step(lookup)
    world.follow()
    held, = paper.positions()
    assert (status(plan), held["qty"], held["stop"], held["target"], json.loads(held["plan"])["period"]) == ("done", 10, 90.0, 130.0, "6M")
    assert "Bought 10" in world.said[-1]
    world.price["ABC"] = 89.0
    world.now = moment(TUESDAY, 10, 2)
    paper.step(lookup)  # the stop loss is the TEST account's own
    assert not paper.positions()


@pytest.mark.parametrize("price,after,word", [(103.0, "approved", "above the range"), (97.0, "approved", "below the range"), (89.0, "skipped", "stop loss"), (131.0, "skipped", "target")])
def test_a_price_gap_stops_the_entry(world, price, after, word):
    plan = approved()
    world.price["ABC"] = price
    assert send(world) == 0 and status(plan) == after and word in store.get(plan)["note"]
    assert not db.rows("SELECT * FROM orders")


def test_a_bad_order_book_only_delays_and_the_day_ends_without_the_trade(world, monkeypatch):
    plan = approved()
    world.book = False
    assert send(world) == 0 and "order book" in store.get(plan)["note"]
    world.now = moment(TUESDAY, 15)
    assert [p["note"] for p in store.expire()] == ["This price source sent no order book"]


def test_a_quiet_or_closed_market_sends_nothing(world, monkeypatch):
    plan = approved()
    whole = feeds.quotes
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {s: Quote(q.price, 100.0, q.ts - 86400) for s, q in whole(items).items()})
    assert send(world) == 0 and "looks closed" in store.get(plan)["note"]
    monkeypatch.setattr(feeds, "quotes", whole)
    world.now = moment(TUESDAY, 9, 20)
    assert send(world) == 0  # before the chosen time


def test_free_delayed_prices_still_work_for_test_money(world):
    world.realtime, world.book = False, False
    plan = approved()
    assert world.go() == 1 and status(plan) == "sent"


def test_a_restart_in_the_middle_of_sending_never_sends_twice(world):
    first, second = approved(), approved(symbol="XYZ")
    store.claim(first)
    paper.place(lookup("ABC"), "BUY", 10, "LIMIT", 100.5, "CNC", 90.0, 130.0)  # placed, and then the program died
    store.claim(second)  # died before placing
    execution.recover(world.tell)
    assert (status(first), status(second)) == ("sent", "skipped")
    assert send(world) == 0 and len(db.rows("SELECT * FROM orders")) == 1


def test_an_order_that_does_not_fill_is_cancelled_when_time_is_up(world):
    plan = approved()
    send(world)
    world.price["ABC"] = 102.0
    world.now = moment(TUESDAY, 15)
    paper.step(lookup)
    world.follow(True)
    assert status(plan) == "skipped" and db.one("SELECT status FROM orders")["status"] == "CANCELLED"


def test_the_day_report_leaves_positions_open(world):
    approved()
    send(world)
    world.now = moment(TUESDAY, 10, 1)
    paper.step(lookup)
    world.follow()
    world.now = moment(TUESDAY, 15, 35)
    runner.step(world.now)
    assert len(paper.positions()) == 1 and "1 done" in store.bell()[0]["title"] and "all left open" in store.bell()[0]["text"]
    runner.step(world.now)
    assert len(store.bell()) == 1


def test_switched_off_means_off(world, monkeypatch):
    plan, started = approved(), []
    monkeypatch.setattr(runner, "start_research", started.append)
    config.update({"auto_on": False})
    runner.step(world.now)
    world.now = moment(TUESDAY, 21)
    runner.step(world.now)
    assert not started and not db.rows("SELECT * FROM orders") and status(plan) == "skipped"
    config.update({"auto_on": True})
    runner.step(world.now)
    assert started == ["2026-12-30"]


# ---------- the morning, with real money ----------

def test_real_orders_are_off_after_every_start_and_whenever_power_changes(z, world):
    plan = approved("power")
    guard.set_power(False)
    assert execution.real_problem() == "POWER is off" and send(world) == 0
    guard.set_power(True, "POWER")  # POWER alone allows nothing
    assert not execution.allowed() and send(world) == 0 and "Allow real orders" in store.get(plan)["note"]
    execution.allow(True)
    assert send(world) == 1 and len(z.book) == 1
    guard.halt()
    assert not execution.allowed()


def test_approving_never_switches_power_on(world, monkeypatch):
    monkeypatch.setattr(guard, "_power", False)
    approved("power")
    assert not guard.power_on() and not execution.allowed()
    with pytest.raises(guard.GuardError):
        execution.allow(True)


def test_a_real_trade_gets_its_stop_loss_and_is_sent_once(z, world):
    plan = approved("power")
    assert send(world) == 1 and send(world) == 0
    o, = z.book
    assert (o["transaction_type"], o["quantity"], o["order_type"], o["product"], o["tag"]) == ("BUY", 10, "LIMIT", "CNC", store.get(plan)["tag"])
    z.fill(o["order_id"])
    assert "stop loss and target placed" in guard.protect_filled()[0] and len(z.sent) == 1
    world.follow()
    assert status(plan) == "done" and store.get(plan)["filled"] == 10


def test_an_unclear_answer_is_looked_up_and_never_sent_again(z, world, monkeypatch):
    plan = approved("power")
    z.timeout = True  # it arrives, but the answer is lost
    send(world)
    z.timeout = False
    assert status(plan) == "unsure" and send(world) == 0 and len(z.book) == 1
    world.follow()
    assert status(plan) == "sent" and "did reach Zerodha" in world.said[-1]
    lost = approved("power", symbol="XYZ")
    send(world)
    z.book.pop()
    store.mark(lost, "unsure")
    world.now = moment(TUESDAY, 10, 6)
    monkeypatch.setattr(execution, "_asked", -1e9)
    world.follow()
    assert status(lost) == "failed" and "never reached" in store.get(lost)["note"]


def test_a_crash_while_sending_real_money_is_found_again_and_protected(z, world, monkeypatch):
    plan, whole = approved("power"), kite.place_order

    class Crash(BaseException):
        pass

    def dies(*a, **k):
        whole(*a, **k)
        raise Crash
    monkeypatch.setattr(kite, "place_order", dies)
    with pytest.raises(Crash):
        send(world)
    monkeypatch.setattr(kite, "place_order", whole)
    monkeypatch.setattr(guard, "_first_pass", True)  # a new start
    execution.recover(world.tell)
    assert status(plan) == "unsure"
    z.fill(z.book[0]["order_id"])
    said = guard.protect_filled()
    assert any("did reach Zerodha" in s for s in said) and any("stop loss and target placed" in s for s in said)
    world.follow()
    monkeypatch.setattr(execution, "_asked", -1e9)
    world.follow()
    assert status(plan) == "done" and len(z.book) == 1


def test_zerodhas_refusal_is_final(z, world, monkeypatch):
    plan = approved("power")

    def refused(*a, **k):
        raise kite.KiteError("Insufficient funds", status=400)
    monkeypatch.setattr(kite, "place_order", refused)
    assert send(world) == 0 and status(plan) == "failed" and "Insufficient funds" in store.get(plan)["note"]
    assert not db.rows("SELECT * FROM protect")


def test_a_lost_connection_or_delayed_prices_stop_new_real_orders(z, world, monkeypatch):
    plan = approved("power")
    monkeypatch.setattr(kite, "connected", lambda *a: False)
    assert send(world) == 0 and "not signed in" in store.get(plan)["note"]
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    world.realtime = False
    assert send(world) == 0 and "live prices" in store.get(plan)["note"] and not z.book


def test_test_only_never_touches_real_money(z, world):
    plan = approved("power")
    config.update({"auto_mode": "test"})
    assert send(world) == 0 and not z.book and "not set" in store.get(plan)["note"]


def test_the_limits_of_the_order_gate_still_apply(z, world):
    config.update({"power_max_order": 500.0})
    plan = approved("power")
    assert send(world) == 0 and "above your limit" in store.get(plan)["note"] and not z.book


def test_an_order_you_are_reviewing_yourself_is_left_alone(z, world):
    mine = guard.prepare(lookup("XYZ"), "BUY", 5, "LIMIT", 100.0, "CNC", 90.0, 120.0, feeds.quotes([lookup("XYZ")])["XYZ"])
    approved("power")
    assert send(world) == 1
    assert guard.confirm(mine["ticket"])["order_id"] and len(z.book) == 2


def test_a_part_filled_real_order_keeps_what_it_got(z, world, monkeypatch):
    plan = approved("power")
    send(world)
    z.fill(z.book[0]["order_id"], 4)
    world.follow(True)
    assert z.book[0]["status"] == "CANCELLED"
    monkeypatch.setattr(execution, "_asked", -1e9)
    world.follow(True)
    assert status(plan) == "done" and store.get(plan)["filled"] == 4 and "other 6 did not fill" in store.get(plan)["note"]
    assert "stop loss and target placed" in guard.protect_filled()[0]


# ---------- the screen ----------

def test_the_page_can_do_everything_it_offers(world, monkeypatch):
    api = Api(allow_power=False)
    monkeypatch.setattr(kite, "connected", lambda *a: False)
    assert api.automation_accounts()["data"]["power"] == {"error": "Zerodha is not signed in"}
    assert not api.automation_set(True, "everything")["ok"] and api.automation_set(True, "both")["ok"] and config.get("auto_mode") == "both"
    plan = saved()
    store.ring("Hello", "text")
    bell = api.bell()["data"]
    assert bell["unseen"] == 1 and bell["plans"][0]["id"] == plan
    api.bell_seen()
    assert api.bell()["data"]["unseen"] == 0
    assert api.automation_decide(plan, 1, True)["data"]["status"] == "approved"
    assert not api.automation_decide(plan, True, True)["ok"]
    view = api.automation()["data"]
    assert view["on"] and [d["session"] for d in view["days"]] == [TUESDAY, "2026-12-30"] and view["days"][0]["plans"][0]["id"] == plan
    assert not api.automation_real(True)["ok"]  # the browser version may never trade real money
    assert "approved will not be sent" in api._unfinished()
    assert not api.automation_run("anything")["ok"] and api.automation_day(TUESDAY)["ok"]
    assert api.automation_set(False)["ok"] and not config.get("auto_on") and api._doing() == "Automation is off"

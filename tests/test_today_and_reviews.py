"""The day's profit, the kept answers of Reanalyze, and approved trades that you order yourself."""
# ruff: noqa: F811  (the make-believe market comes from test_automation)
import time

import pytest
from test_automation import MONDAY, TUESDAY, lookup, moment, pick, world  # noqa: F401

from skymoney import config, db, reviews, today
from skymoney.api import Api
from skymoney.automation import market_days, proposals, runner, store
from skymoney.broker import guard, kite, paper
from skymoney.data import universe

FRIDAY, SATURDAY, SUNDAY, NEXT_MONDAY = "2027-01-01", "2027-01-02", "2027-01-03", "2027-01-04"


@pytest.fixture
def api(world, monkeypatch):
    a = Api(allow_power=False)
    monkeypatch.setattr(a, "_lookup", lookup)
    return a


def trade(side, qty, price, world, stop=None):
    """An order that fills at this price, without slippage."""
    paper.place(lookup("ABC"), side, qty, "MARKET", None, "CNC", stop, None)
    paper._fill(db.one("SELECT * FROM orders WHERE status='PENDING'"), price, world.now.timestamp())


def day(world):
    s = paper.summary(lookup)
    return today.test(s, lookup), s


# ---------- the day's profit ----------

def test_shares_held_overnight_count_from_the_last_close(world):
    world.now = moment(MONDAY, 10)
    trade("BUY", 100, 90.0, world)
    world.now, world.price["ABC"] = moment(TUESDAY, 11), 103.0  # yesterday's close is 100
    out, s = day(world)
    assert out["today"] and out["day"] == TUESDAY and out["pnl"] == pytest.approx(300)
    assert s["positions"][0]["day_pnl"] == pytest.approx(300) and s["pnl"] > 1200  # the total profit is another number


def test_buying_and_selling_during_the_day_changes_it(world):
    world.now = moment(MONDAY, 10)
    trade("BUY", 100, 90.0, world)
    world.now, world.price["ABC"] = moment(TUESDAY, 11), 103.0
    before = paper.account()["cash"] + 100 * 100.0  # what the account was worth at yesterday's close
    trade("BUY", 50, 102.0, world)
    trade("SELL", 120, 104.0, world)
    out, s = day(world)
    assert out["pnl"] == pytest.approx(s["total"] - before) and out["pct"] == pytest.approx(100 * out["pnl"] / before)
    trade("SELL", 30, 104.0, world)  # all gone, and the day's result stays
    out, s = day(world)
    assert not s["positions"] and out["pnl"] == pytest.approx(s["total"] - before)


@pytest.mark.parametrize("when", [(SATURDAY, 12), (SUNDAY, 20), (NEXT_MONDAY, 9)])
def test_on_days_off_it_stays_that_of_the_last_trading_day(world, monkeypatch, when):
    world.now = moment("2026-12-31", 10)
    trade("BUY", 100, 90.0, world)
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": FRIDAY, "rows": {}})
    world.now, world.price["ABC"] = moment(*when), 103.0
    s = paper.summary(lookup)
    out = today.test(s, lambda x: lookup(x) | {"prev": 101.0, "close": 103.0})
    assert out["day"] == FRIDAY and not out["today"] and out["pnl"] == pytest.approx(200)


def test_a_share_that_did_not_trade_today_adds_nothing(world, monkeypatch):
    world.now = moment(MONDAY, 10)
    trade("BUY", 100, 90.0, world)
    old = world.now.timestamp()
    world.now = moment(TUESDAY, 11)
    monkeypatch.setattr(today.feeds, "quotes", lambda items, *a, **k: {i["symbol"]: today.feeds.Quote(103.0, 100.0, old) for i in items})
    assert day(world)[0]["pnl"] == pytest.approx(0)


def test_zerodha_counts_holdings_from_the_close_and_adds_the_days_trades(monkeypatch):
    held = [{"last_price": 110, "close_price": 100, "quantity": 5, "opening_quantity": 10}, {"last_price": 50, "close_price": 0, "quantity": 9}]
    monkeypatch.setattr(kite, "_call", lambda m, path, **k: held if "holdings" in path else {"net": [{"m2m": -25.0, "quantity": 0}, {"m2m": 5, "quantity": 3}]})
    assert kite.day_profit() == 10 * 10 - 20


def test_zerodhas_result_is_kept_once_the_day_is_over(world, monkeypatch):
    now = {"pnl": 500.0}
    monkeypatch.setattr(kite, "day_profit", lambda: now["pnl"])
    world.now = moment(FRIDAY, 16)
    assert today.power({"total": 100_500.0})["pnl"] == 500
    world.now, now["pnl"] = moment(SATURDAY, 12), 0.0  # Zerodha has cleared the day
    out = today.power({"total": 100_500.0})
    assert out["pnl"] == 500 and out["day"] == FRIDAY and out["pct"] == pytest.approx(0.5)
    world.now = moment(NEXT_MONDAY, 10)
    assert today.power({"total": 1.0})["pnl"] == 0


# ---------- kept answers ----------

@pytest.mark.parametrize("made, ends", [((TUESDAY, 11), "2026-12-30"), ((TUESDAY, 8), TUESDAY), ((FRIDAY, 18), NEXT_MONDAY), ((SATURDAY, 12), NEXT_MONDAY), ((SUNDAY, 23), NEXT_MONDAY)])
def test_an_answer_lasts_until_nine_on_the_next_trading_day(made, ends):
    assert reviews.until(moment(*made).timestamp()) == moment(ends, 9)


def test_answers_are_kept_a_new_one_replaces_the_old_and_they_end(world):
    world.now = moment(FRIDAY, 18)
    reviews.keep("test", [{"symbol": "ABC", "verdict": "keep"}, {"symbol": "XYZ", "verdict": "sell"}])
    world.now = moment(SATURDAY, 12)
    reviews.keep("test", [{"symbol": "ABC", "verdict": "change"}])
    assert {r["symbol"]: r["verdict"] for r in reviews.load("test")} == {"ABC": "change", "XYZ": "sell"} and not reviews.load("power")
    assert [r["symbol"] for r in reviews.view("test", [{"symbol": "ABC", "kind": "equity"}])["rows"]] == ["ABC"]  # sold since: not shown
    world.now = moment(NEXT_MONDAY, 8, 59)
    assert len(reviews.load("test")) == 2
    world.now = moment(NEXT_MONDAY, 9)
    assert not reviews.load("test")


def test_on_a_day_off_you_are_reminded_until_the_news_was_read(world):
    held = [{"symbol": "ABC", "kind": "equity", "product": "CNC"}, {"symbol": "MF1", "kind": "mf", "product": "CNC"}]
    world.now = moment(FRIDAY, 18)
    reviews.keep("test", [{"symbol": "ABC"}])
    assert reviews.view("test", held)["due"] == []
    world.now = moment(SATURDAY, 12)
    assert reviews.view("test", held)["due"] == ["ABC"]
    reviews.keep("test", [{"symbol": "ABC"}])
    assert reviews.view("test", held)["due"] == []
    world.now = moment(SUNDAY, 12)
    assert reviews.view("test", held)["due"] == ["ABC"]


def test_the_bell_reminds_once_on_a_day_off_also_with_the_automation_off(world):
    from skymoney import config
    config.update({"auto_on": False})
    world.now = moment(FRIDAY, 10)
    trade("BUY", 10, 100.0, world)
    runner.step(world.now)
    assert not world.pushed
    for hour in (9, 11, 15):
        world.now = moment(SATURDAY, hour)
        runner.step(world.now)
    assert world.pushed == ["Read the news about your holdings"]


# ---------- ordering an approved trade yourself ----------

def approved(mode="test", **kw):
    i = store.propose(TUESDAY, mode, {**pick(**kw), "qty": 10}, proposals.expiry(TUESDAY))[0]
    store.approve(i, 1)
    return i


def test_the_share_page_shows_its_approved_trade(world):
    i = approved()
    store.propose(TUESDAY, "power", {**pick(), "qty": 5}, proposals.expiry(TUESDAY))
    assert [p["mode"] for p in store.for_share("ABC", "power")] == ["power", "test"] and store.for_share("ABC", "test")[0]["id"] == i and not store.for_share("XYZ", "test")


def test_ordering_it_yourself_stops_the_automation(world, api):
    i, other = approved(), approved(symbol="XYZ")
    r = api.test_order("ABC", "BUY", 10, "LIMIT", 101.0, "CNC", 90.0, 130.0)
    assert r["ok"] and r["data"]["taken"] == 1 and store.get(i)["status"] == "hand" and store.get(other)["status"] == "approved"
    world.go(), world.go()
    assert db.one("SELECT COUNT(*) AS n FROM orders WHERE symbol='ABC'")["n"] == 1
    assert store.propose(TUESDAY, "test", {**pick(), "qty": 10}, proposals.expiry(TUESDAY)) == (i, "kept")


def test_a_trailing_stop_is_asked_for_by_you_and_by_the_settings(world, api):
    trail = lambda: db.one("SELECT trail FROM orders ORDER BY id DESC")["trail"]
    api.test_order("ABC", "BUY", 10, "LIMIT", 101.0, "CNC", 90.0, 130.0, None, False, True)
    assert trail() == 1
    config.update({"trail_long": True})  # the automation follows the settings
    approved(symbol="XYZ")
    world.go(), world.go()
    assert db.one("SELECT trail FROM orders WHERE symbol='XYZ'")["trail"] == 1


def test_a_refused_order_gives_the_approval_back(world, api):
    i = approved()
    assert not api.test_order("ABC", "BUY", 10, "LIMIT", 101.0, "CNC", 150.0, 130.0)["ok"]
    assert store.get(i)["status"] == "approved" and store.claim(i)


def test_other_orders_leave_the_approval_alone(world, api):
    i = approved("power")
    assert api.test_order("ABC", "BUY", 10, "LIMIT", 101.0, "CNC", 90.0, 130.0)["data"]["taken"] == 0
    assert store.get(i)["status"] == "approved"


def test_it_cannot_be_ordered_while_the_automation_is_sending_it(world, api):
    i = approved()
    store.claim(i)
    r = api.test_order("ABC", "BUY", 10, "LIMIT", 101.0, "CNC", 90.0, 130.0)
    assert not r["ok"] and "at this moment" in r["error"] and not db.rows("SELECT * FROM orders")


@pytest.mark.parametrize("answer, status", [(None, "hand"), (guard.GuardError("Refused"), "approved"), (guard.Unsure("Lost"), "hand")])
def test_a_real_order_of_yours_takes_it_over_and_an_unclear_answer_never_gives_it_back(world, api, monkeypatch, answer, status):
    i = approved("power")
    guard._tickets["T"] = {"order": {"symbol": "ABC", "side": "BUY", "short": False, "cover": False}, "until": time.monotonic() + 60, "auto": False}

    def confirm(ticket):
        if answer:
            raise answer
        return {"order_id": "1", "amo": False}
    monkeypatch.setattr(guard, "confirm", confirm)
    assert api.confirm_order("T")["ok"] is (answer is None) and store.get(i)["status"] == status
    guard._tickets.clear()


def test_before_the_open_the_last_trading_day_still_counts():
    assert market_days.newest(moment(TUESDAY, 9, 14)).isoformat() == MONDAY and market_days.newest(moment(TUESDAY, 9, 15)).isoformat() == TUESDAY

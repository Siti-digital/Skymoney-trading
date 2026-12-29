"""Changes to what the automation analyses: every section with its own number, the shares that
may never use real money, short sales for one day, and the speedometer that only shows."""

import types

import pytest
from test_automation import TUESDAY, account, approved, lookup, moment, pick, row, send, status, world, z  # noqa: F401

from skymoney import bot, config, db, scanner
from skymoney.analysis import ensemble
from skymoney.api import Api
from skymoney.automation import execution, proposals, research, runner, store
from skymoney.broker import paper
from skymoney.data import universe, watch


def share(n, series="EQ"):
    return {"symbol": f"N{n}", "name": f"N{n} Ltd", "sector": "IT", "isin": "", "kind": "equity", "series": series, "close": 100.0, "turnover": 1e9, "mcap": 1e12 - n}


def short(symbol="ABC", **kw):
    return pick(symbol, side="SELL", short=True, product="MIS", entry_low=99.0, entry_high=101.0, stop=104.0, target=95.0, period="intraday", kind="equity", sell=80, **kw)


@pytest.fixture
def day(world, monkeypatch):  # noqa: F811
    config.update({"mood": "intraday", "auto_short": True})
    monkeypatch.setattr(watch, "of", lambda s, series="EQ": {"lists": [], "band": 0, "same_day": True, "day": TUESDAY, "problem": ""})
    monkeypatch.setattr(watch, "band", lambda s: 0)
    return world


# ---------- how many of each section ----------

def test_the_numbers_start_as_they_were_and_max_grows_with_the_section(world, monkeypatch):  # noqa: F811
    size = {"n": 300}
    monkeypatch.setattr(universe, "members", lambda seg: [share(n) for n in range(size["n"])])
    found = {r["key"]: r for r in research.sections()}
    assert [k for k, r in found.items() if r["on"]] == ["large", "mid", "small"] and [found[k]["want"] for k in ("large", "mid", "small", "etf")] == [100, 150, 250, 50]
    config.update({"auto_n_small": 0, "auto_n_mid": 400})
    found = {r["key"]: r for r in research.sections()}
    assert found["small"]["use"] == 300 and found["mid"]["use"] == 300  # MAX, and more than there are
    size["n"] = 340
    assert {r["key"]: r for r in research.sections()}["small"]["use"] == 340


def test_the_intraday_mood_leaves_out_bonds_funds_and_shares_without_same_day_trades(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(universe, "members", lambda seg: [share(1), share(2, "BE")])
    assert {"bond", "mf"} <= {r["key"] for r in research.sections()} and research.sections()[0]["there"] == 2
    config.update({"mood": "intraday"})
    assert not {"bond", "mf"} & {r["key"] for r in research.sections()} and research.sections()[0]["there"] == 1


@pytest.mark.parametrize("want,usual", [(250, True), (700, True), (0, True), (40, False)])
def test_every_company_is_judged_once_and_the_usual_group_teaches(world, monkeypatch, want, usual):  # noqa: F811
    monkeypatch.setattr(universe, "members", lambda seg: [share(n) for n in range(900)])
    config.update({"auto_n_small": want})
    parts = research._parts("small")
    judged = [f"N{n}" for n in range(250)] if parts[0][1] is None else []
    for crowd, only in parts:
        if only is not None:
            assert only <= {i["symbol"] for i in crowd} and len(crowd) >= research.COMPANY
            judged += only
    assert (parts[0][1] is None) == usual and len(judged) == len(set(judged)) == (want or 900)


def scan(rows, seg="small"):
    s = scanner.Scan()
    s.segment, s.rows = seg, rows
    return s


@pytest.fixture
def night(world, monkeypatch):  # noqa: F811
    """A night whose shares the test sets, section by section."""
    n = types.SimpleNamespace(rows={}, late=None)

    def build(seg, count, sector, held, view=""):
        found = n.rows.get(seg)
        if isinstance(found, Exception):
            raise found
        return scan(found, seg)
    monkeypatch.setattr(scanner, "build", build)
    monkeypatch.setattr(scanner, "build_part", lambda seg, crowd, only, view: scan([r for r in n.rows[seg] if r["symbol"] in only], seg))
    monkeypatch.setattr(research, "_parts", lambda seg: [([], None if seg in scanner.WHOLE else {r["symbol"] for r in n.rows[seg]})])
    monkeypatch.setattr(research, "_keep_score", lambda *a: None)
    monkeypatch.setattr(research, "snapshot", lambda r, s, rank=1, among=0: {"symbol": r["symbol"], "segment": s.segment, "rank": rank, "among": among, "risks": []})
    monkeypatch.setattr(research, "wake_ai", lambda: "off")
    monkeypatch.setattr(research, "comment", lambda *a: {"status": "off"})
    monkeypatch.setattr(research, "_mood", lambda: {})
    return n


def test_a_share_that_fails_a_check_takes_nobodys_place(night):
    thin = [row(symbol=f"THIN{n}", buy=95, turnover=1e6) for n in range(12)]
    good = [row(symbol=f"GOOD{n}", buy=70 + n) for n in range(12)]
    night.rows = {"large": thin + good, "mid": [], "small": []}
    out = research.study(TUESDAY)
    assert [p["symbol"] for p in out["picks"]][:2] == ["GOOD11", "GOOD10"] and out["qualified"] == 10
    removed = out["parts"][0]["removed"]
    assert removed["Too little trading"] == 12 and removed["Passed every check, but not among the strongest 10 of its section"] == 2
    config.update({"auto_top": 3})
    assert research.study(TUESDAY)["qualified"] == 3


def test_a_share_in_two_sections_is_suggested_once_and_a_broken_section_costs_only_itself(night):
    config.update({"auto_new": True})
    night.rows = {"large": [row(symbol="A")], "mid": RuntimeError("no prices"), "small": [row(symbol="B")], "new": [row(symbol="B"), row(symbol="C")]}
    out = research.study(TUESDAY)
    assert sorted(p["symbol"] for p in out["picks"]) == ["A", "B", "C"] and "Mid cap could not be analysed: no prices" in out["problems"][0]
    config.update({"auto_new": False})
    night.rows = {k: RuntimeError("no prices") for k in ("large", "mid", "small")}
    with pytest.raises(RuntimeError):
        research.study(TUESDAY)


def test_each_kind_has_checks_of_its_own(world):  # noqa: F811
    fund = {"action": "BUY", "kind": "mf", "fund": {"years": 5.0}}
    assert research.screen(fund) == [] and research.screen({**fund, "fund": {"years": 1.2}})
    bond = {"action": "BUY", "kind": "bond", "turnover": 5e6, "bond": {"ytm": 7.1, "type": "gsec"}}
    assert research.screen(bond) == [] and research.screen({**bond, "turnover": 1e4})
    etf = row(kind="etf", health="Fund", health_score=None, premium=0.2)
    assert research.screen(etf) == [] and research.screen({**etf, "premium": 2.0}) and research.screen({**etf, "premium": None})
    assert "trading history" in research.screen(row(bars=60))[0]


# ---------- never real money ----------

def test_penny_stocks_and_new_arrivals_are_never_suggested_for_real(world, monkeypatch):  # noqa: F811
    listed = {"ABC": {"listed": "03-JAN-2005"}, "NEW": {"listed": "01-DEC-2026"}}
    monkeypatch.setattr(universe, "listed_equities", lambda: listed)
    config.update({"penny_price": 1.0, "new_listing_days": 30})  # smaller sections do not get round the rule
    assert universe.risky("ABC", 100) == "" and universe.risky("ABC", 15) == "Penny stock" and universe.risky("NEW", 100) == "New arrival" and universe.risky("WHO", 100)
    listed["NEW"]["listed"] = "01-APR-2026"  # 9 months ago
    assert universe.risky("NEW", 100) == "New arrival"
    for p in (pick("NEW"), pick("ABC", price=15.0, entry_low=14.9, entry_high=15.1, stop=13.0, target=20.0)):  # both came from the small cap section
        assert len(proposals.fit("test", [p], account())[0]) == 1
        out, left = proposals.fit("power", [p], account())
        assert not out and "never uses real money" in left[0]["why"]
    monkeypatch.setattr(universe, "listed_equities", lambda: 1 / 0)  # when the list cannot be read, nothing is taken for safe
    assert proposals.fit("power", [pick("ABC")], account())[0] == []


@pytest.mark.parametrize("body", [{}, {"kind": "mf"}, {"kind": "bond"}, {"kind": "etf"}, {"side": "SELL", "short": True, "product": "MIS", "stop": 104.0, "target": 95.0}])
def test_the_rule_is_asked_again_before_anything_is_sent(z, world, monkeypatch, body):  # noqa: F811
    """Even if such a trade was somehow approved for real money."""
    monkeypatch.setattr(universe, "listed_equities", lambda: {"ABC": {"listed": "01-DEC-2026"}})
    plan = approved("power", **body)
    assert send(world) == 0 and send(world) == 0
    assert status(plan) == "skipped" and not z.book


def test_a_share_that_became_a_penny_stock_overnight_is_not_bought_for_real(z, world, monkeypatch):  # noqa: F811
    plan = approved("power", price=20.5, entry_low=19.0, entry_high=21.0, stop=17.0, target=30.0)
    world.price["ABC"] = 19.5
    send(world)
    assert status(plan) == "skipped" and not z.book


def test_etfs_use_real_money_only_after_you_say_so(world):  # noqa: F811
    etf = pick("GOLDBEES", kind="etf")
    assert not proposals.fit("power", [etf], account())[0]
    config.update({"auto_etf_real": True})
    assert proposals.fit("power", [etf], account())[0]


def test_a_fund_is_bought_with_test_money_at_the_next_official_price(world, monkeypatch):  # noqa: F811
    fund = {"symbol": "MF1", "name": "A Fund", "isin": "", "sector": "Flexi", "kind": "mf", "series": "MF", "close": 50.0, "turnover": 0.0}
    body = pick("MF1", kind="mf", price=50.0, stop=None, target=None, entry_low=None, entry_high=None, period=None, ev_pct=None, turnover=0.0, sector="Flexi")
    out, _ = proposals.fit("test", [body], account())
    assert out[0]["value"] <= 15_000 and out[0]["at_risk"] is None
    plan = store.propose(TUESDAY, "test", out[0], proposals.expiry(TUESDAY))[0]
    store.approve(plan, 1)
    execution.pass_over(lambda s: fund, world.tell, world.now)
    o = db.one("SELECT * FROM orders")
    assert status(plan) == "sent" and o["symbol"] == "MF1" and o["status"] == "PENDING"
    execution.follow(lambda s: fund, world.tell, True)
    assert status(plan) == "sent"  # it fills after the close, so the end of the entry window does not cancel it


# ---------- short sales ----------

def test_a_short_sale_is_sized_by_its_stop_and_its_full_value(day):
    out, _ = proposals.fit("test", [short()], account())
    x = out[0]
    assert x["value"] == x["qty"] * 101 <= 15_000 and x["at_risk"] == x["qty"] * 5 <= 1000 and x["at_target"] == x["qty"] * 4
    assert proposals.fit("test", [short()], account(held=["ABC"]))[1][0]["why"] == "You already hold it"
    config.update({"auto_max_new": 1})  # Buys and short sales share the same limits
    assert [x["symbol"] for x in proposals.fit("test", [short(), pick("XYZ")], account())[0]] == ["ABC"]


def test_an_approved_short_sale_is_sold_with_its_stop_and_bought_back(day):
    plan = approved(**short())
    assert send(day) == 1
    day.now = moment(TUESDAY, 10, 1)
    assert paper.step(lookup) == 1
    held = paper.positions()[0]
    assert held["qty"] == -10 and held["stop"] == 104.0 and held["product"] == "MIS"
    day.follow()
    assert status(plan) == "done" and "Sold short 10" in store.get(plan)["note"]
    day.price["ABC"], day.now = 104.5, moment(TUESDAY, 11)
    paper.step(lookup)
    execution.close_day(lookup, day.tell, day.now)
    assert not paper.positions() and status(plan) == "closed" and "Bought back 10" in store.get(plan)["note"]


@pytest.mark.parametrize("price,after,why", [(104.5, "skipped", "stop loss"), (94.0, "skipped", "target"), (102.5, "approved", "above the range"), (97.0, "approved", "below the range")])
def test_a_short_sale_waits_for_the_range_you_approved(day, price, after, why):
    plan = approved(**short())
    day.price["ABC"] = price
    assert send(day) == 0 and status(plan) == after and why in store.get(plan)["note"]


def test_a_locked_or_barred_share_is_not_sold_short(day, monkeypatch):
    from skymoney.analysis import locks
    plan = approved(**short())
    monkeypatch.setattr(locks, "now", lambda q, band: "up")
    assert send(day) == 0 and "not sold short" in store.get(plan)["note"]
    monkeypatch.setattr(watch, "of", lambda s, series="EQ": {"same_day": False})
    assert send(day) == 0 and status(plan) == "skipped"


def test_changing_the_mood_takes_short_sales_back(day):
    plan = approved(**short())
    config.update({"mood": "long"})
    runner.mood_changed()
    assert status(plan) == "withdrawn"


def test_which_shares_may_be_sold_short(day):
    r = row(action="SELL", buy=20, sell=80, short={"stop": 104.0}, plan=None, view="1D")
    assert research.screen_short(r) == []
    assert research.screen_short({**r, "price": 12.0}) and research.screen_short({**r, "symbol": "NOBODY"}) and research.screen_short({**r, "turnover": 1e6})
    assert research.screen_short({**r, "short": None}) and research.screen_short({**r, "view": "6M"})


def test_short_sales_come_only_when_switched_on(night, monkeypatch):
    config.update({"mood": "intraday"})
    monkeypatch.setattr(research, "is_day", lambda r: True)
    night.rows = {"large": [row(symbol="ABC", action="SELL", buy=10, sell=90, short={"stop": 104.0}, view="1D")], "mid": [], "small": []}
    assert research.study(TUESDAY)["picks"] == []
    config.update({"auto_short": True})
    assert [p["symbol"] for p in research.study(TUESDAY)["picks"]] == ["ABC"]


# ---------- the live bot's short sales ----------

def test_the_bot_counts_a_short_sale_the_other_way_round():
    call, at = {"at": moment(TUESDAY, 10).timestamp(), "short": True, "days": 1}, {"price": 100.0, "stop": 104.0, "target": 95.0}
    assert bot.result(call, at, 95.0) == pytest.approx(5.0) and bot.result({}, at, 95.0) == pytest.approx(-5.0)
    assert "a loss of 4.0%" in bot.ending("stop", call, at, 104.0, 20) and "Sell votes fell to 30%" in bot.ending("votes", call, at, 100.0, 70)
    import pandas as pd
    f = lambda *bars: pd.DataFrame(bars, columns=["open", "high", "low", "close"], index=pd.date_range("2026-12-29 10:15", periods=len(bars), freq="15min"))  # noqa: E731
    now = moment(TUESDAY, 11)
    assert bot.reached_today(f((100, 105, 94, 100)), call, at, now) == ("stop", 104.0)  # both in one candle counts as the stop
    assert bot.reached_today(f((100, 101, 99, 100), (94, 96, 93, 95)), call, at, now) == ("target", 94)
    assert bot.reached_today(f((106, 107, 105, 106)), call, at, now) == ("stop", 106)
    assert bot.reached_today(f((100, 103, 96, 100)), call, at, now) == ("", 0.0)


def test_the_bot_says_short_sale_only_for_shares_that_can_be_bought_back(day):
    r = {"symbol": "ABC", "kind": "equity", "price": 100.0, "buy": 20, "action": "SELL", "action_why": "Most strategies vote sell", "view": "1D", "short": {"stop": 104.0}}
    saved = {"signal": "WATCH", "ended": 0, "why": "", "call": None}
    said = lambda r, own=False: bot.word(r, saved, None, own, day.now.date())[0]  # noqa: E731
    assert said(r) == "SHORT" and said({**r, "price": 12.0}) == "WATCH" and said(r, own=True) == "SELL" and said({**r, "view": "6M"}) == "SELL"


# ---------- the speedometer ----------

def test_the_gauge_uses_the_votes_and_their_weights():
    vote = lambda family, score, weight: {"family": family, "score": score, "weight": weight}  # noqa: E731
    said = [vote("trend", 1.0, 1.0), vote("trend", -1.0, 1.0), vote("reversion", 0.8, 1.0), vote("flow", None, 1.0), vote("factor", -0.9, 2.0), vote("trend", 0.05, 1.0)]
    g = ensemble.gauge(said)
    assert (g["for"], g["against"], g["of"]) == (2, 2, 6) and g["trend"] == 51 and g["reversion"] > 90 and g["flow"] is None and "factor" not in g


def test_nothing_in_the_engine_reads_the_gauge():
    from pathlib import Path
    for f in Path(ensemble.__file__).parents[1].rglob("*.py"):
        if f.name not in ("ensemble.py", "scanner.py", "bot.py", "api.py"):
            assert "gauge" not in f.read_text("utf-8"), f


def test_the_settings_page_can_ask_for_the_sections(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(universe, "members", lambda seg: [share(1)])
    assert [r["key"] for r in Api(allow_power=False).automation_sections()["data"]][:3] == ["large", "mid", "small"]

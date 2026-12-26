"""The four signals, news, charts, top performers, the AI choices and Reanalyze."""
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import brain, clock, config, db, movers, scanner, vault
from skymoney.analysis import plan, trend
from skymoney.api import Api
from skymoney.data import chart, feeds, news, universe
from skymoney.data.feeds import Quote
from skymoney.net import NetError

DAYS = pd.bdate_range("2025-01-01", periods=160)


def frame(close):
    return pd.DataFrame({"X": close}, index=DAYS[:len(close)])


# ---------- signals ----------

def test_a_steady_fall_is_told_from_a_zigzag():
    rng = np.random.default_rng(3)
    fall, rise = 100 * np.exp(np.cumsum(rng.normal(-0.006, 0.006, 160))), 100 * np.exp(np.cumsum(rng.normal(0.006, 0.006, 160)))
    zigzag = 100 + 5 * np.sin(np.arange(160) * 2 * np.pi / 8)
    assert trend.falling(frame(fall))["X"].iloc[-60:].mean() > 0.6 and not trend.falling(frame(rise))["X"].any()
    assert trend.erratic(frame(zigzag))["X"].iloc[-60:].all()
    assert not trend.erratic(frame(fall))["X"].iloc[-1] and not trend.erratic(frame(rise))["X"].iloc[-1]


def test_signals_use_only_the_past():
    p = make_panel(days=300)
    for f in (trend.falling, trend.erratic):
        pd.testing.assert_frame_equal(f(p.close).iloc[:250], f(p.close.iloc[:250]))


def test_each_signal_has_its_own_colour():
    css = (Path(scanner.__file__).parent / "ui" / "app.css").read_text("utf-8")
    found = {a: re.search(rf"\.act\.{a}\b[^{{]*{{ color: var\((--[\w-]+)\)", css)[1] for a in ("BUY", "SELL", "WATCH", "AVOID")}
    assert found == {"BUY": "--up-ink", "SELL": "--down-ink", "WATCH": "--blue-ink", "AVOID": "--yellow-ink"}


# ---------- plans ----------

def test_every_period_is_planned_and_five_years_is_never_suggested():
    f = make_panel(days=500, drift=0.0015).frame("S0")
    price = float(f["close"].iloc[-1])
    plans = plan.make_all(f, "S0", price, 0.002, 0.003, paths=1500)
    assert set(plans) == set(plan.EVERY) and len(plan.PERIODS) == 10
    for key, p in plans.items():
        assert p["stop"] < price < p["target"] and 0 <= p["p_target"] + p["p_stop"] <= 1.001 and p["max_days"] == plan.EVERY[key].days
    assert plan.best_period({**plans, "5Y": plans["5Y"] | {"pace": 99}}, "positional") != "5Y"


def test_a_short_plan_is_turned_upside_down():
    f = make_panel(days=500).frame("S1")
    price = float(f["close"].iloc[-1])
    p = plan.make_short(f, "S1", price, -0.003, 0.001, paths=2000)
    assert p["target"] < price < p["stop"] and p["side"] == "SELL" and p["max_days"] == 1 and p["p_target"] >= 0.12
    better = plan.make_short(f, "S1", price, -0.008, 0.001, paths=2000)
    assert better["ev_pct"] >= plan.make_short(f, "S1", price, 0.008, 0.001, paths=2000)["ev_pct"]


def test_checking_an_old_plan_against_new_prices():
    f = make_panel(days=500).frame("S2")
    price = float(f["close"].iloc[-1])
    near, far = plan.check(f, "S2", price, price * 0.99, price * 1.2, 20, 0.0, 2000), plan.check(f, "S2", price, price * 0.8, price * 1.2, 20, 0.0, 2000)
    assert near["p_stop"] > far["p_stop"] and near["days"] == 20
    assert plan.check(f, "S2", price, None, None, 5, 0.0, 1000)["p_target"] == 0


# ---------- Reanalyze ----------

@pytest.mark.parametrize("now,evs,price,verdict", [
    ({"ev_pct": 1.0}, {"9M": 2.0}, 100, "keep"), ({"ev_pct": -1.0}, {"9M": 2.0}, 100, "change"), ({"ev_pct": -1.0}, {"9M": -2.0, "1W": -2.0}, 100, "sell"), ({"ev_pct": 1.0}, {"9M": 2.0}, 80, "sell")])
def test_reanalyze_verdicts(monkeypatch, now, evs, price, verdict, bull=0.3, bear=0.3):
    p = make_panel(days=300)
    s = scanner.Scan()
    s.segment, s.items, s.panel = "large", {"S0": {"symbol": "S0", "name": "S", "kind": "equity", "series": "EQ"}}, p
    s.health, s.news = {"S0": {"verdict": "Strong"}}, {}
    s.signals = type("X", (), {k: p.close * 0 + v for k, v in (("bull", bull), ("bear", bear), ("composite", bull - bear))})()
    s.calib = type("C", (), {"lookup": lambda self, x: {"lead": 0.0}})()
    monkeypatch.setattr(scanner, "_live_price", lambda item, quotes, f: (price, 0.0))
    monkeypatch.setattr(plan, "check", lambda *a: {"p_target": .3, "p_stop": .3, "p_gain": .5, "pace": .1, "days": 10, "paths": 100, **now})
    monkeypatch.setattr(plan, "make_all", lambda *a, **k: {x: {"style": x, "label": plan.PERIODS[x].label, "ev_pct": v, "pace": v} for x, v in evs.items()})
    held = {"symbol": "S0", "kind": "equity", "qty": 5, "avg": 90, "stop": 85.0, "target": 130.0, "product": "CNC", "plan": {"left": 10, "period": "3M", "days": 63}}
    out = scanner._review(s, held, {})
    assert out["verdict"] == verdict and out["why"]
    assert out["best"] == ("9M" if verdict in ("keep", "change") else None)
    if verdict == "change":
        assert "looks best" in out["why"]
        monkeypatch.setattr(plan, "make_all", lambda *a, **k: {x: {"style": x, "label": plan.PERIODS[x].label, "ev_pct": v, "pace": v} for x, v in (("6M", 0.5), ("1Y", 3.0))})
        out = scanner._review(s, held, {})  # the section's usual hold is offered as that, not as the best on the table
        assert out["best"] == "6M" and "usual hold for large caps" in out["why"] and "best" not in out["why"]


def test_reanalyze_sells_when_the_votes_have_gone(monkeypatch):
    test_reanalyze_verdicts(monkeypatch, {"ev_pct": 1.0}, {"9M": 2.0}, 100, "sell", bull=0.1, bear=0.6)


# ---------- news ----------

def test_headline_tone():
    assert news.tone("ABC profit jumps 40%, wins order") > 0.5 > 0 > news.tone("ABC under probe for fraud, shares crash")
    assert news.tone("Company denies fraud reports") > news.tone("Company faces fraud reports")
    assert news.tone("Nifty rallies: 5 stocks to buy", company=True) == 0
    assert news.lean([])["word"] == "None"
    now = time.time()
    good = [{"tone": 0.8, "at": now}] * 4
    assert news.lean(good)["word"] == "Good" and news.lean(good + [{"tone": -1, "at": now}] * 9)["word"] == "Bad"


def test_a_hostile_feed_is_harmless():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><channel><item><title>&b;</title></item></channel></rss>'
    try:
        assert news._items(bomb, "X") == []
    except Exception as exc:
        assert "ntit" in type(exc).__name__


def test_company_names_match_whole_words_only():
    about = news._about("Titan Company Limited", "TITAN")
    assert about.search("Titan shares rise") and not about.search("Titanic returns") and not about.search("titanium prices")


# ---------- charts ----------

def test_chart_ranges(monkeypatch):
    f = make_panel(days=700).frame("S0")
    f.index = pd.bdate_range(end=clock.now().date(), periods=700)
    monkeypatch.setattr(chart.prices, "load", lambda s: {"S0": f})
    monkeypatch.setattr(feeds, "quotes", lambda items, max_age=None: {})
    chart._memo.clear()
    item = {"symbol": "S0", "kind": "equity"}
    day, week = chart.candles(item, "5M")["rows"], chart._daily(item, 700, 7)
    assert 95 < len(day) < 115 and 90 < len(week) < 105
    for t, o, hi, lo, c, _ in week:
        assert lo <= min(o, c) and hi >= max(o, c) and datetime.fromtimestamp(t, clock.IST).weekday() == 0
    with pytest.raises(ValueError):
        chart.candles(item, "2D")
    with pytest.raises(ValueError):
        chart.candles({"symbol": "MF1", "kind": "mf"}, "1D")
    assert list(chart.SPANS) == ["1D", "5D", "1W", "1M", "5M", "10M", "1Y", "5Y", "10Y"]


# ---------- top performers ----------

@pytest.fixture
def day_files(monkeypatch):
    def rows(shift):
        return {f"S{i}|EQ": {"close": 100 + i + shift, "prev": 120.0, "turnover": 5e7, "series": "EQ"} for i in range(41)} | {"TINY|EQ": {"close": 200, "prev": 100, "turnover": 1e5, "series": "EQ"}}
    monkeypatch.setattr(universe, "listed_equities", lambda: {f"S{i}": {"name": f"C{i}"} for i in range(41)} | {"TINY": {"name": "T"}})
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": "2026-12-24", "rows": rows(0)})
    monkeypatch.setattr(universe, "day_file", lambda d: rows(1) if d == date(2026, 12, 23) else None)
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 25, 11, 0, tzinfo=clock.IST))  # Christmas: no trading
    monkeypatch.setattr(feeds, "quotes", lambda *a: {})
    movers.board.update(at=0.0, today=None, before=None)
    movers._short = []


def test_both_days_are_ranked_from_the_official_files(day_files, monkeypatch):
    monkeypatch.setattr(movers, "_pool", lambda: [])
    out = movers.view()
    assert out["today"]["day"] == "2026-12-24" and out["before"]["day"] == "2026-12-23" and not out["live"]
    up, down = out["today"]["up"], out["today"]["down"]
    assert [r["symbol"] for r in up[:2]] == ["S40", "S39"] and down[0]["symbol"] == "S0" and len(up) == len(down) == 20
    assert "TINY" not in {r["symbol"] for r in up}  # far too little trading to sell out of


def test_live_prices_replace_the_file_during_the_day(day_files, monkeypatch):
    pool = [{"symbol": f"S{i}", "name": f"C{i}", "kind": "equity"} for i in range(30)]
    monkeypatch.setattr(movers, "_pool", lambda: pool)
    at = clock.now().timestamp()
    monkeypatch.setattr(feeds, "quotes", lambda items, age=None: {i["symbol"]: Quote(100 + int(i["symbol"][1:]) - 15, 100.0, at) for i in items if i["symbol"].startswith("S") and i["symbol"][1:].isdigit()})
    monkeypatch.setattr(feeds, "active", lambda: type("F", (), {"realtime": True, "name": "upstox", "room": lambda self: 2000})())
    out = movers.refresh()
    assert out["live"] and out["today"]["day"] == "2026-12-25" and out["before"]["day"] == "2026-12-24"
    assert out["today"]["up"][0]["symbol"] == "S29" and out["today"]["down"][0]["symbol"] == "S0"


def test_refresh_time_follows_the_choice_within_limits(monkeypatch):
    left = {"n": 2000}
    monkeypatch.setattr(feeds, "active", lambda: type("F", (), {"realtime": True, "name": "upstox", "room": lambda self: left["n"]})())
    assert config.get("movers_every") == 300 and config.get("movers_show") == 10
    config.update({"movers_every": 1})
    monkeypatch.setattr(movers, "_asked", time.time())
    assert movers.pause() == 1
    left["n"] = 100
    assert movers.pause() == 15
    monkeypatch.setattr(movers, "_asked", 0.0)
    assert movers.pause() == 60  # nobody is looking
    for bad in (0, 3601, "x"):
        with pytest.raises(ValueError):
            config.update({"movers_every": bad})


# ---------- AI ----------

GOOD = {"summary": "s", "for": ["a"], "against": ["b"], "news_tone": "good", "tilt": 99, "stop_option": 0, "target_option": 5, "period_option": 1}


@pytest.mark.parametrize("who", list(brain.CLOUD))
def test_cloud_answers_are_boxed_in_and_keys_stay_in_headers(monkeypatch, who):
    sent = {}

    def fake(method, url, **kw):
        sent.update(url=url, **kw)
        body = {"stop_reason": "end_turn", "model": "m", "content": [{"type": "text", "text": json.dumps(GOOD)}]} if who == "claude" else {"choices": [{"message": {"content": json.dumps(GOOD)}}]}
        return json.dumps(body).encode()
    monkeypatch.setattr(brain, "request", fake)
    vault.put(f"{who}_api_key", "secret-key-123456")
    config.update({"ai_provider": who, f"ai_model_{who}": "model-x"})
    out = brain.explain({"company": "ABC"}, [90.0], [110.0], ["6M", "9M"])
    assert out["tilt"] == 5 and out["stop"] == 90.0 and out["target"] is None and out["period"] == "9M" and out["cloud"]
    assert "secret-key" not in sent["url"] + sent["data"] and "secret-key" in str(sent["headers"]) and sent["url"].startswith("https://")


def test_a_refused_key_is_explained_without_showing_it(monkeypatch):
    def refuse(*a, **k):
        raise NetError("no", 401)
    monkeypatch.setattr(brain, "request", refuse)
    vault.put("gpt_api_key", "secret-key-123456")
    config.update({"ai_provider": "gpt", "ai_model_gpt": "m"})
    with pytest.raises(brain.BrainError, match="did not accept your key") as e:
        brain.explain({}, [], [])
    assert "secret" not in str(e.value)


def test_no_key_means_nothing_is_sent():
    config.update({"ai_provider": "claude"})
    with pytest.raises(brain.BrainError, match="key in Settings"):
        brain.explain({}, [], [])
    with pytest.raises(ValueError):
        config.update({"ai_provider": "evil"})


def test_the_ai_never_hears_about_your_money(monkeypatch):
    """What goes to a cloud model is the same whether or not you own the share."""
    monkeypatch.setattr(scanner.ensemble, "votes", lambda *a: [])
    row = {"symbol": "ABC", "name": "ABC Ltd", "sector": "IT", "kind": "etf", "price": 100, "buy": 60, "hit": 50, "base": 49, "health": "Strong", "warnings": [], "plan": None,
           "news": {"word": "None"}, "owned": False, "action": "BUY", "action_why": "Strong votes"}
    mine = scanner._facts(row | {"owned": True, "action": "PART SELL", "action_why": "You are 41% up on 73 shares", "avg": 71.3, "qty": 73})
    assert set(scanner._facts(row)) - set(mine) == {"signal", "signal_reason"}
    assert not re.search("PART SELL|73|41%|71.3|owned", json.dumps(mine))


# ---------- backtest futures ----------

def test_backtest_futures_are_checked(monkeypatch):
    seen = {}
    monkeypatch.setattr(scanner, "backtest_section", lambda *a: seen.update(options=a), raising=False)
    api = Api(allow_power=False)
    for bad in (499, 10_001, "many", None, True):
        r = api.backtest("large", 50, "", {"exits": "9M", "futures": bad})
        assert not r["ok"], bad
    db.close()


def test_sessions_are_counted_without_weekends(monkeypatch):
    from skymoney import holding
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 24, 12, tzinfo=clock.IST))
    monday = datetime(2026, 12, 14, 10, tzinfo=clock.IST).timestamp()
    assert holding.sessions_since(monday) == 8 and holding.sessions_since(clock.now().timestamp()) == 0
    assert holding.sessions_since((clock.now() + timedelta(days=3)).timestamp()) == 0

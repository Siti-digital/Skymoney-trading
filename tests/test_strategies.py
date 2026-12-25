from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney.analysis import ensemble, plan
from skymoney.analysis.strategies import LIBRARY
from skymoney.data.prices import Panel


def cut(p, n):
    return Panel(*(getattr(p, f).iloc[:n] for f in ("open", "high", "low", "close", "volume")), p.index.iloc[:n])


@pytest.mark.parametrize("s", LIBRARY, ids=lambda s: s.key)
def test_no_strategy_sees_the_future(s, panel):
    """Scores for past days must be identical when later days do not exist yet."""
    full, early = s.run(panel).iloc[:500], s.run(cut(panel, 500))
    pd.testing.assert_frame_equal(full, early, check_exact=False, rtol=1e-7, atol=1e-7)


@pytest.mark.parametrize("s", LIBRARY, ids=lambda s: s.key)
def test_scores_are_bounded_and_present(s, panel):
    x = s.run(panel).clip(-1, 1).iloc[300:].to_numpy()
    assert np.isnan(x).mean() < 0.02 and np.nanstd(x) > 0.01


def test_combined_history_does_not_see_the_future(panel):
    full, early = ensemble.build(panel), ensemble.build(cut(panel, 500))
    pd.testing.assert_frame_equal(full.composite.iloc[:499], early.composite.iloc[:499], check_exact=False, rtol=1e-7, atol=1e-7)


def test_new_listing_abstains_instead_of_failing():
    p = make_panel(days=300)
    for f in (p.open, p.high, p.low, p.close, p.volume):
        f.iloc[:285, 0] = np.nan
    sig = ensemble.build(p)
    scores = [v["score"] for v in ensemble.votes(sig, "S0")]
    assert None in scores and all(x is None or -1 <= x <= 1 for x in scores)


def test_vote_shares_add_up():
    assert sum(ensemble.split_votes(0.3, 0.1)) == 100
    assert ensemble.split_votes(float("nan"), 0.1) == (50, 50)
    for sell in (0, 0.2, 0.8):
        assert sum(ensemble.three_way(0.4, 0.2, 0.4, sell, 0.1)) == 100
    assert ensemble.three_way(0.5, 0.1, 0.4, 0.8)[2] > ensemble.three_way(0.5, 0.1, 0.4, 0.0)[2]


@pytest.mark.parametrize("style", plan.STYLES)
def test_plan_is_ordered_and_consistent(style, panel):
    f = panel.frame("S3")
    price = float(f["close"].iloc[-1])
    p = plan.make(f, "S3", price, style, 0.004, 0.0035)
    assert p["stop"] < price < p["target"]
    assert p["p_target"] + p["p_stop"] <= 1.0001 and p["rr"] <= plan.MAX_RR + 0.1
    assert 1 <= p["low_days"] <= p["days"] <= p["high_days"] <= plan.STYLES[style].days
    assert p == plan.make(f, "S3", price, style, 0.004, 0.0035)  # same answer every time


def test_levels_sit_on_the_right_side(panel):
    f = panel.frame("S2")
    price = float(f["close"].iloc[-1])
    z = plan.levels(f, price)
    assert all(x["price"] < price for x in z["support"]) and all(x["price"] > price for x in z["resistance"])


def test_position_size_respects_every_limit():
    s = plan.size(100, 95, 1_000_000, 1_000_000, 1, 15, 1e9)
    assert s["qty"] == 1500 and s["limit"] == "maximum position"
    assert plan.size(100, 80, 1_000_000, 1_000_000, 1, 15, 1e9)["qty"] == 500
    assert plan.size(100, 80, 1_000_000, 10_000, 1, 15, 1e9)["qty"] == 99
    assert plan.size(100, 80, 1_000_000, 1_000_000, 1, 15, 1e6)["qty"] == 100
    assert plan.size(100, 100, 1_000_000, 1_000_000, 1, 15, 1e9)["qty"] == 0


def test_owned_position_advice(panel):
    f = panel.frame("S1")
    price = float(f["close"].iloc[-1])
    z = plan.levels(f, price)
    stopped = plan.manage(f, price, price * 1.1, 10, price * 1.01, None, z, 5, 15)
    assert stopped["sell_qty"] == 10
    heavy = plan.manage(f, price, price, 100, price * 0.8, price * 1.5, z, 30, 15)
    assert heavy["sell_qty"] >= 50
    hit = plan.manage(f, price, price * 0.8, 9, price * 0.7, price * 0.99, z, 5, 15)
    assert 0 < hit["sell_qty"] < 9 and hit["trail_stop"] < price


def test_tick_rounding():
    assert plan.tick(100.026, size=0.05) == 100.0 and plan.tick(100.026, down=False, size=0.05) == 100.05
    assert plan.tick(0.3, size=0.1) == 0.3


def test_only_weak_or_unknown_companies_get_short_trades():
    style = {v: plan.choose_style(v, 2.0, 5e8, "EQ")[0] for v in ("Strong", "Average", "Weak", "Unknown")}
    assert style == {"Strong": "positional", "Average": "positional", "Weak": "short", "Unknown": "short"}


def test_each_section_has_its_own_usual_hold():
    from skymoney import config, scanner
    assert [scanner.usual_hold(s) for s in ("large", "mid", "small")] == ["6M", "6M", "6M"]
    assert not any(scanner.usual_hold(s) for s in ("penny", "etf", "new", "bond", "mf"))  # not tested, so nothing is claimed
    assert scanner.usual_hold("mid", "short") is None  # a weak company keeps its short trade
    before = config.load()
    try:
        config.update({"hold_mid": "best", "hold_small": "1Y"})
        assert scanner.usual_hold("mid") is None and scanner.usual_hold("small") == "1Y"
        with pytest.raises(ValueError):
            config.update({"hold_mid": "5Y"})
    finally:
        config.update({k: before[k] for k in ("hold_mid", "hold_small")})


def test_the_usual_hold_wins_only_when_it_has_a_plan():
    plans = {"3M": {"pace": 0.9}, "6M": {"pace": 0.2}, "9M": {"pace": 0.1}}
    assert plan.best_period(plans, "positional") == "3M"
    assert plan.best_period(plans, "positional", "9M") == "9M"
    assert plan.best_period(plans, "positional", "1Y") == "3M"


def test_a_buy_needs_the_suggested_hold_to_pay():
    from skymoney import scanner
    good, bad = {"ev_pct": 2.0}, {"ev_pct": -1.0}
    row = {"owned": False, "kind": "equity", "sector": "IT", "atr_pct": 2.0, "trend": {}, "health": "Average", "turnover": 5e8, "short": None, "buy": 80, "style_why": "why"}
    assert scanner._action(row | {"usual": "9M", "exact": good, "plan": bad})[0] == "BUY"
    assert scanner._action(row | {"usual": "9M", "exact": bad, "plan": good}) == ("WATCH", "Votes are positive, but costs eat the expected gain")
    assert scanner._action(row | {"usual": None, "exact": good, "plan": bad})[0] == "WATCH"
    assert scanner._action(row | {"usual": "9M", "exact": None, "plan": None})[0] == "WATCH"


def test_a_backtest_starts_on_the_sections_usual_hold(monkeypatch):
    from skymoney import scanner
    from skymoney.api import Api
    ran = []
    monkeypatch.setattr(scanner.job, "start", lambda name, work: work())
    monkeypatch.setattr(scanner, "run_backtest", lambda segment, count, sector, rules, years: ran.append(rules["exits"]))
    api, chosen = Api(), {"mid": "9M", "small": "3M"}
    monkeypatch.setattr(scanner, "usual_hold", lambda segment, style="positional": chosen.get(segment, "6M" if segment == "large" else None))
    for segment, options in (("large", {}), ("mid", {}), ("small", {}), ("etf", {}), ("mid", {"exits": "swing"})):
        assert api.backtest(segment, 50, "", options)["ok"], segment
    assert ran == ["positional", "9M", "3M", "positional", "swing"]


def test_more_futures_steady_the_chances(panel):
    f, day = panel.frame("S3"), 30
    p = float(f["close"].iloc[-1])

    def spread(paths):
        return np.std([(plan._futures(f, day, 0, seed, paths)["high"].max(1) >= 1.05).mean() for seed in range(12)])
    assert spread(10_000) < 0.6 * spread(500)
    for paths in (500, 10_000):
        made = plan.make(f, "S3", p, "positional", 0.004, 0.0035, paths=paths)
        assert f"{paths:,}" in made["sim"] and 0 < made["p_target"] + made["p_stop"] <= 1


def test_live_plans_use_the_futures_setting():
    from skymoney import config
    assert config.get("futures") == 5000
    for bad in (0, 499, 10_001, "many"):
        with pytest.raises(ValueError):
            config.update({"futures": bad})
    source = (Path(plan.__file__).parents[1] / "scanner.py").read_text("utf-8")
    calls = [x.split("\n")[0] for name in ("make_all(", "make_short(", "check(") for x in source.split(f"plan.{name}")[1:]]
    assert len(calls) >= 5 and all('config.get("futures")' in c or "futures" in c for c in calls), calls

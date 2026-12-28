"""The maths behind the promises: futures, learning, health, the strongest ten, tax and luck."""
import json
import math

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import backtest, scanner
from skymoney.analysis import ensemble, fundamentals, plan
from skymoney.broker import costs
from skymoney.data import past, prices


def share(daily, days=700, seed=4, last=None):
    """Prices that go nowhere, moving `daily` a day, or `last` a day in the latest 40 days."""
    r = np.random.default_rng(seed).normal(0, 1, days)
    r = (r - r.mean()) / r.std() * daily
    if last:
        r[-40:] *= last / daily
    c = 100 * np.exp(np.cumsum(r))
    f = pd.DataFrame({"open": c, "high": c * (1 + daily / 3), "low": c * (1 - daily / 3), "close": c, "volume": 1e6}, index=pd.bdate_range("2022-01-03", periods=days))
    return f


# ---------- simulated futures ----------

@pytest.mark.parametrize("daily", [0.008, 0.02, 0.04])
def test_a_jumpy_share_gets_no_free_profit(daily):
    """The average path earns the market's growth and the share's lead, whatever its swings."""
    for drift in (0.0, 0.001):
        sim = plan._futures(share(daily), 60, drift, 7, 20_000)
        assert math.log(sim["close"][:, -1].mean()) == pytest.approx(60 * (plan.MARKET + drift), abs=4 * daily * math.sqrt(60 / 20_000))


def test_a_lead_fades_but_the_markets_growth_goes_on():
    end = plan._futures(share(0.01), 248, 0.001, 7, 20_000)["close"].mean(0)
    assert math.log(end[-1]) == pytest.approx(248 * plan.MARKET + plan.FADE * 0.001, abs=0.006)


def test_a_wild_month_does_not_last_for_ever():
    sim = plan._futures(share(0.01, last=0.03), 120, 0.0, 7, 8000)["close"]
    steps = np.diff(np.log(sim), axis=1).std(0)
    assert steps[:5].mean() > 1.4 * steps[-20:].mean()


def test_the_cost_of_a_trade_is_paid_once():
    sim = plan._futures(share(0.01), 126, 0.0, 7, 4000)
    never = np.full(len(sim["close"]), 127)
    free, paid = (plan._outcome(sim, 0.0, math.inf, never, never, c, 126)["ev"] for c in (0.0, 0.004))
    assert free - paid == pytest.approx(0.004)


# ---------- learning ----------

def test_the_lead_is_measured_against_the_average_share():
    c = ensemble.Calibration(np.array([0.0]), np.array([.4, .6]), np.array([-0.01, 0.03]), .5, 900, np.array([-0.02, 0.02]))
    assert c.lookup(-1)["lead"] == pytest.approx(-0.02) and c.lookup(1)["lead"] == pytest.approx(0.02)
    assert ensemble.Calibration.unpack(json.loads(json.dumps(c.pack()))).lookup(1) == c.lookup(1)


def test_strategies_learn_from_past_members_and_judge_only_todays(monkeypatch):
    p = make_panel(days=400, names=6)
    parts = [(p.close.index[0].date(), ["S0", "S5"]), (p.close.index[200].date(), ["S0", "S1"])]
    monkeypatch.setattr(past, "left_prices", lambda names: {})
    asked = {}

    def load(names, progress=None, age=0.0):
        asked["former"], asked["age"] = list(names), age
        return {s: p.frame(s) for s in names}
    monkeypatch.setattr(prices, "load", load)
    monkeypatch.setattr(prices, "_join_events", lambda f: f)
    monkeypatch.setattr(prices, "load_panel", lambda names, progress=None, extra=None: prices.Panel(*(getattr(p, k)[[*names, *extra]] for k in ("open", "high", "low", "close", "volume")), p.index))
    g = scanner._load_group(["S0", "S1", "S2"], parts)
    assert asked == {"former": ["S5"], "age": scanner.FORMER_AGE}
    assert list(g.member.iloc[100]) == [True, False, False, True] and list(g.member.iloc[300]) == [True, True, False, False]
    assert list(g.member.iloc[-1]) == [True, True, True, False]  # today's list is judged today, whatever the last official list says


def test_a_ready_made_record_is_used_as_it_is():
    p = make_panel(days=300)
    keys = [s.key for s in ensemble.LIBRARY]
    sig = ensemble.build(p, {k: 3.0 if k == keys[0] else -3.0 for k in keys})
    assert sig.tstat[keys[0]] == 3.0 and sig.weights[keys[0]][-1] > 1.2 and max(sig.weights[k][-1] for k in keys[1:]) < 0.1


def test_the_ten_strongest_buys_are_marked_in_order():
    rows = [{"action": "WATCH" if n % 4 == 0 else "BUY", "top": None} for n in range(30)]
    scanner._mark_strongest(rows)
    assert [r["top"] for r in rows if r["top"]] == list(range(1, 11)) and rows[0]["top"] is None and scanner.TOP == backtest.Rules.max_positions


# ---------- company health ----------

def company(profit=(130, 120, 110, 100), interest=(5, 5, 5, 5), debt=(50, 50, 50, 50), pe=20.0):
    n = len(profit)
    return {"info": {"trailingPE": pe, "marketCap": 1e12}, "years": ["2026-03-31"], "sales": [1300, 1200, 1100, 1000], "ebit": [max(p, 0) * 1.5 for p in profit], "profit": list(profit), "interest": list(interest),
            "gross": [400] * n, "assets": [1500] * n, "equity": [900] * n, "debt": list(debt), "cur_assets": [500] * n, "cur_liab": [300] * n, "shares": [10] * n, "ltd": [40] * n, "ocf": [1.1 * abs(p) for p in profit], "fcf": [60] * n}


def test_more_profit_never_lowers_the_score():
    for pe in (12.0, 25.0, 60.0):
        scores = [fundamentals.assess(company((p, 120, 110, 100), pe=pe))["score"] for p in range(40, 260, 10)]
        assert scores == sorted(scores)


def test_a_loss_is_never_better_than_a_small_profit():
    small, loss = (fundamentals.assess(company((p, 120, 110, 100), pe=q)) for p, q in ((5, 60.0), (-40, None)))
    assert loss["score"] < small["score"] and loss["pillars"]["Growth"] <= small["pillars"]["Growth"] and loss["pillars"]["Value"] == 0


def test_missing_interest_is_not_called_perfect():
    blank = lambda debt: fundamentals.assess(company(interest=(None,) * 4, debt=(debt,) * 4))["pillars"]["Safety"]  # noqa: E731
    known = fundamentals.assess(company(interest=(0,) * 4, debt=(1200,) * 4))["pillars"]["Safety"]
    assert blank(1200) < known and blank(0) == 100


# ---------- tax and luck ----------

def test_a_years_tax_by_hand():
    tax, owed = costs.income_tax(100_000, 0)
    assert tax == pytest.approx(20_800) and owed == (0, 0)
    assert costs.income_tax(0, 200_000)[0] == pytest.approx(0.13 * 75_000)
    tax, owed = costs.income_tax(-50_000, 200_000)  # a short-term loss also reduces long-term profit
    assert tax == pytest.approx(0.13 * 25_000) and owed == (0, 0)
    tax, owed = costs.income_tax(-50_000, 0)
    assert tax == 0 and costs.income_tax(80_000, 0, owed)[0] == pytest.approx(0.208 * 30_000)
    assert costs.income_tax(50_000, -80_000)[0] == pytest.approx(0.208 * 50_000)  # but not the other way round


def test_tax_leaves_the_account_once_a_financial_year():
    days = pd.bdate_range("2024-01-01", "2025-12-31")
    values = np.linspace(1e6, 1.3e6, len(days))
    out = backtest.after_tax(days, values, [("2024-03-01", 50_000, 60), ("2024-06-03", 100_000, 60), ("2025-02-03", -40_000, 60), ("2025-06-02", 60_000, 400)])
    left = out / values
    first, second = days.get_loc(pd.Timestamp("2024-03-29")), days.get_loc(pd.Timestamp("2025-03-31"))
    assert left[first - 1] == 1 and left[first] == pytest.approx(1 - 10_400 / values[first])
    assert left[second - 1] == left[first] and left[second] == pytest.approx(left[first] * (1 - 0.208 * 60_000 / values[second]))
    assert left[-1] == pytest.approx(left[second])  # the long-term profit of the last year is below the free amount
    earned = backtest.after_tax(days, values, [], np.full(len(days), 0.5))
    assert (earned[-1] / values[-1] - 1) == pytest.approx(0.5 * 0.06 * (1 - 0.312) * len(days) / 248, rel=0.03)


def test_the_report_shows_tax_idle_cash_and_all_tries():
    p = make_panel(seed=3, drift=0.001)
    r = backtest.lab(p, ensemble.build(p), backtest.Rules())
    assert r["tries"] == backtest.TRIES >= 150
    assert r["after_tax"]["engine"] <= r["stats"]["cagr"] + 0.05 and r["after_tax"]["with_cash"] >= r["after_tax"]["engine"]
    json.dumps(r)


def test_more_tries_make_the_same_result_less_convincing():
    r = np.random.default_rng(2).normal(0.0008, 0.01, 1000)
    few, many = (backtest.confidence(r, n, 0.03) for n in (21, backtest.TRIES))
    assert few > many

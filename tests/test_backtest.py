import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import backtest
from skymoney.broker.costs import charges, round_trip
from skymoney.data.prices import Panel


def test_charges_match_a_hand_calculation():
    # ₹1,00,000 delivery buy: STT 100 + stamp 15 + exchange 3.07 + SEBI 0.1 + GST on the last two
    assert charges("equity", "BUY", "CNC", 100_000) == pytest.approx(100 + 15 + 3.07 + 0.1 + 0.18 * 3.17, abs=0.01)
    assert charges("equity", "SELL", "CNC", 100_000) == pytest.approx(100 + 3.07 + 0.1 + 0.18 * 3.17 + 15.34, abs=0.01)
    # intraday: brokerage capped at ₹20, STT only on the sale
    assert charges("equity", "BUY", "MIS", 100_000) == pytest.approx(20 + 3 + 3.17 + 0.18 * 23.17, abs=0.01)
    assert charges("equity", "SELL", "MIS", 100_000) == pytest.approx(20 + 25 + 3.17 + 0.18 * 23.17, abs=0.01)
    assert round_trip("equity", "CNC", 0, 10) == 0


def test_money_is_conserved(panel):
    """Final cash must equal the start plus the profit of every listed trade."""
    rng = np.random.default_rng(0)
    votes = pd.DataFrame(rng.uniform(0.2, 1, panel.close.shape), panel.close.index, panel.close.columns)
    r = backtest.run(panel, votes, backtest.Rules())
    assert len(r["trades"]) > 50
    assert r["values"][-1] == pytest.approx(1_000_000 + sum(t["pnl"] for t in r["trades"]), abs=2)


def test_no_signal_means_no_trades(panel):
    r = backtest.run(panel, panel.close * 0 + 0.5, backtest.Rules())
    assert not r["trades"] and r["values"][-1] == 1_000_000


def test_trades_open_the_day_after_the_signal(panel):
    votes = panel.close * 0 + 0.5
    votes.iloc[400, 3] = 0.99
    t = backtest.run(panel, votes, backtest.Rules())["trades"][0]
    assert t["opened"] == panel.close.index[401].date().isoformat()
    assert t["entry"] == pytest.approx(panel.open.iloc[401, 3] * 1.001, abs=0.01)


def test_gap_below_the_stop_fills_at_the_worse_price():
    p = make_panel()
    votes = p.close * 0 + 0.5
    votes.iloc[400, 3] = 0.99
    for f in (p.open, p.high, p.low, p.close):
        f.iloc[402:, 3] = p.close.iloc[401, 3] * 0.6
    t = backtest.run(p, votes, backtest.Rules())["trades"][0]
    assert t["why"] == "Stop loss" and t["exit"] == pytest.approx(p.open.iloc[402, 3] * 0.999, abs=0.01)


def test_random_data_is_not_called_skill():
    p = make_panel(seed=5, drift=0.0)
    from skymoney.analysis import ensemble
    r = backtest.lab(p, ensemble.build(p), backtest.Rules())
    assert r["stats"]["confidence"] < 90 and all(x["confidence"] < 95 for x in r["lab"])


# ---------- what makes the test honest ----------

def one_vote(p, day, stock=3):
    votes = p.close * 0 + 0.5
    votes.iloc[day, stock] = 0.99
    return votes


def test_only_members_of_the_day_can_be_bought():
    p = make_panel()
    p.member = pd.DataFrame(True, p.close.index, p.close.columns)
    assert backtest.run(p, one_vote(p, 400), backtest.Rules())["trades"]
    p.member.iloc[400, 3] = False
    assert not backtest.run(p, one_vote(p, 400), backtest.Rules())["trades"]


def test_outsiders_do_not_change_the_ranking():
    """A company that joins later must not affect earlier scores of the members."""
    from skymoney.analysis.strategies import compute
    a, b = make_panel(), make_panel()
    for p in (a, b):
        p.member = pd.DataFrame(True, p.close.index, p.close.columns)
        p.member.iloc[:, 0] = False
    for f in (b.open, b.high, b.low, b.close):
        f.iloc[300:, 0] *= 5
    x, y = compute(a), compute(b)
    for k in x:
        pd.testing.assert_frame_equal(x[k], y[k])
        assert x[k].iloc[:, 0].isna().all()


def test_a_stock_that_stops_trading_is_sold_at_its_last_price():
    p = make_panel()
    for f in (p.open, p.high, p.low, p.close, p.volume):
        f.iloc[402:, 3] = np.nan
    r = backtest.run(p, one_vote(p, 400), backtest.Rules(stop_atr=8, target_r=8))
    t = r["trades"][0]
    assert t["why"] == "Stopped trading" and t["exit"] == pytest.approx(p.close.iloc[401, 3] * 0.999, abs=0.01)
    assert np.isfinite(r["values"]).all()


def test_dividends_reach_the_account_once():
    p = make_panel()
    rules = backtest.Rules(stop_atr=8, target_r=8, max_days=5)
    plain = backtest.run(p, one_vote(p, 400), rules)
    p.dividend = p.close * 0
    p.dividend.iloc[[400, 401, 403], 3] = 2.0  # before buying, on the buying day (too late), and while held
    paid = backtest.run(p, one_vote(p, 400), rules)
    qty = plain["trades"][0]["qty"]
    assert paid["values"][-1] - plain["values"][-1] == pytest.approx(2 * qty, abs=0.01)
    assert paid["trades"][0]["pnl"] - plain["trades"][0]["pnl"] == pytest.approx(2 * qty, abs=0.02)


def test_dividend_is_recovered_from_the_adjusted_close():
    from skymoney.data.prices import _dividends
    f = pd.DataFrame({"close": [100.0, 102, 99, 101], "adj": [97.0588235, 99, 99, 101]})  # ₹3 paid on the third day
    assert _dividends(f).round(4).tolist() == [0, 0, 3, 0]


def test_demerger_is_not_booked_as_a_crash():
    from skymoney.data.prices import _join_events
    days = pd.DatetimeIndex(["2026-04-27", "2026-04-28", "2026-04-29", "2026-05-04"])
    f = pd.DataFrame({k: [100.0, 100, 40, 41] for k in ("open", "high", "low", "close")} | {"volume": [10.0] * 4}, index=days)
    g = _join_events(f)
    assert g["close"].tolist() == [40, 40, 40, 41] and g["volume"].tolist() == [25, 25, 10, 10]
    late = f.set_axis(pd.DatetimeIndex(["2026-01-01", "2026-01-02", "2026-04-29", "2026-05-04"]))
    assert _join_events(late) is late  # reopened after a long halt: the loss is real
    mild = f.assign(open=[100.0, 100, 80, 41])
    assert _join_events(mild) is mild


def test_live_exits_match_the_live_plan_and_never_see_the_future():
    from skymoney.analysis import ensemble, plan
    p = make_panel(drift=0.003)  # a rising market, so some plans are worth taking
    rules = backtest.Rules(exits="swing")
    planner = backtest.Planner(p, ensemble.build(p), rules)
    found = {(t, j): planner(t, j) for t in range(400, 480, 8) for j in range(12)}
    assert any(found.values())
    cut = Panel(*(getattr(p, f).iloc[:480] for f in ("open", "high", "low", "close", "volume")), p.index.iloc[:480])
    early = backtest.Planner(cut, ensemble.build(cut), rules)
    assert found == {k: early(*k) for k in found}
    (t, j), got = next((k, v) for k, v in found.items() if v)
    edge = planner.edges[t - t % ensemble.REFIT].lookup(float(planner.composite[t - 1, j]))["mean"]
    live = plan.make(p.frame(p.symbols[j]).iloc[:t].iloc[-backtest.HISTORY:], p.symbols[j], float(p.close.iloc[t - 1, j]), "swing", edge, planner.cost)
    assert got == (live["stop"], live["target"], live["max_days"])


def test_holding_portfolio_pays_costs_and_keeps_its_money():
    p = make_panel()
    for f in (p.open, p.high, p.low, p.close):
        f.loc[:] = 100.0
    free = backtest.hold(p, backtest._members(p), 63, backtest.Rules())
    assert 0.995 * 1_000_000 < free[-1] < 1_000_000  # flat prices: only costs are lost
    p.close.iloc[500:, 0] = np.nan
    p.open.iloc[500:, 0] = np.nan
    assert backtest.hold(p, backtest._members(p), 63, backtest.Rules())[-1] > 0.99 * 1_000_000


def test_year_returns_multiply_to_the_total():
    days = pd.bdate_range("2023-06-01", periods=500)
    curve = 1_000_000 * np.exp(np.linspace(0, 0.3, 500))
    rows = backtest.by_year(days, {"engine": curve}, 1_000_000)
    assert [r[0] for r in rows] == [2023, 2024, 2025]
    assert np.prod([1 + r[1] / 100 for r in rows]) == pytest.approx(np.exp(0.3), rel=0.002)


def test_past_groups_are_ranked_and_complete():
    from datetime import date

    from skymoney.data import past
    large, mid = past.groups("large", 100), past.groups("mid", 150)
    assert all(len(s) == 100 for _, s in large) and all(len(s) == 150 for _, s in mid)
    assert all(not set(a) & set(b) for (_, a), (_, b) in zip(large, mid))
    starts = [d for d, _ in large]
    assert starts == sorted(starts) and max(b - a for a, b in zip(starts, starts[1:])).days <= 192
    then = dict(large)[date(2023, 1, 8)]
    assert "HDFC" in then and "HDFC" not in large[-1][1]  # merged away in July 2023
    f = past.left_prices(["HDFC"])["HDFC"]
    assert f.index[-1].date() < date(2023, 7, 14) and f["close"].iloc[-1] > 2000
    days = pd.DatetimeIndex(["2022-12-30", "2023-01-09", "2024-01-09"])
    t = past.table(past.current(large, date(2022, 8, 1)), days, ["HDFC", "TCS", "NOTREAL"])
    assert t["HDFC"].tolist() == [True, True, False] and t["TCS"].all() and not t["NOTREAL"].any()


def test_a_wrong_unit_for_a_few_days_is_not_a_profit():
    """Yahoo shows some ETFs ten or a hundred times too low, or high, for part of their history."""
    from skymoney.data.prices import _join_events
    days = pd.bdate_range("2019-12-02", periods=30)
    true = np.linspace(100, 110, 30)
    for wrong in (0.01, 0.1, 10.0):
        c = true.copy()
        c[8:15] *= wrong
        c[20] *= wrong
        f = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1000.0}, days)
        g = _join_events(f)
        assert g["close"].iloc[-1] == pytest.approx(110)
        assert g["close"].pct_change().abs().max() < 0.02
        assert g["close"].iloc[0] == pytest.approx(100, rel=0.05)
    penny = pd.DataFrame({k: [1.0, 1.0, 1.45, 1.4] for k in ("open", "high", "low", "close")} | {"volume": 1.0}, days[:4])
    assert _join_events(penny) is penny

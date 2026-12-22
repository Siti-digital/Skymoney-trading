import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import backtest
from skymoney.broker.costs import charges, round_trip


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
    assert r["curve"][-1][1] == pytest.approx(1_000_000 + sum(t["pnl"] for t in r["trades"]), abs=2)


def test_no_signal_means_no_trades(panel):
    r = backtest.run(panel, panel.close * 0 + 0.5, backtest.Rules())
    assert not r["trades"] and r["curve"][-1][1] == 1_000_000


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

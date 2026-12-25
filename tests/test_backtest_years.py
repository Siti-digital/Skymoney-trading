from datetime import date

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import backtest, scanner
from skymoney.api import Api
from skymoney.data import past, prices, universe


def test_long_periods_are_split_without_gaps_or_overlaps():
    for a in range(2008, 2027):
        for b in range(a, 2027):
            runs = scanner._stretches(a, b)
            assert [y for x, z in runs for y in range(x, z + 1)] == list(range(a, b + 1))
            assert all(z - x < 6 for x, z in runs)


def test_joined_stretches_compound():
    assert backtest._chain([np.array([100.0, 120]), np.array([110.0, 50])], 100).tolist() == pytest.approx([100, 120, 132, 60])


def test_history_file_survives_packing():
    bars = [[733000, 10.0, 11.0, 9.5, 10.5, 1000], [733001, 0.35, 0.4, 0.3, 0.35, 0], [733005, 54321.05, 54400.0, 54000.0, 54100.1, 12_345_678]]
    body = {"built": "x", "lists": [{"from": "2008-01-01", "symbols": ["A"]}], "nifty": [[733000, 60.5]], "prices": {"A": bars, "B": bars[:1]}, "repairs": {"C": bars[1:]}}
    back = past.unpack(past.pack(body))
    assert back["lists"] == body["lists"] and back["nifty"] == body["nifty"]
    for got, sent in ((back["prices"]["A"], bars), (back["prices"]["B"], bars[:1]), (back["repairs"]["C"], bars[1:])):
        assert got[:, 0].tolist() == [b[0] for b in sent]
        assert np.allclose(got[:, 1:5], np.array(sent)[:, 1:5], rtol=2e-5) and np.allclose(got[:, 5], np.array(sent)[:, 5], rtol=1e-3)


def test_old_lists_cover_every_half_year_and_keep_failures():
    large = past.groups("large", 100)
    assert large[0][0] == date(2008, 1, 1) and all(len(s) == 100 for _, s in large)
    assert "SATYAMCOMP" in dict(large)[date(2008, 7, 1)] and "RCOM" in dict(large)[date(2010, 1, 1)]
    crash = past.left_prices(["SATYAMCOMP"])["SATYAMCOMP"]["close"]
    assert crash[pd.Timestamp("2009-01-07")] < 0.3 * crash[pd.Timestamp("2009-01-06")]  # the fraud day must stay in


def test_repaired_history_joins_smoothly(monkeypatch):
    ours = [[date(2020, 1, d).toordinal(), 10, 10, 10, 10 + d, 100] for d in (1, 2, 3)]
    monkeypatch.setattr(past, "_file", lambda: {"repairs": {"X": ours}, "prices": {}})
    days = pd.DatetimeIndex(["2020-01-02", "2020-01-03", "2020-01-06"])
    f = pd.DataFrame({k: [99.0, 26, 28] for k in ("open", "high", "low", "close")} | {"volume": 5.0, "adj": [90.0, 13, 14]}, index=days)
    g = past.repaired("X", f)
    assert g["close"].tolist() == [22, 24, 26, 28] and g["adj"].tolist() == [11, 12, 13, 14]
    assert past.repaired("OTHER", f) is f


@pytest.mark.parametrize("years", [[2007, 2010], [2015, 2012], [2020, 2999], [2010], "2010", [True, 2012], [2010.5, 2012]])
def test_bad_years_are_refused(years):
    assert not Api().backtest("large", 50, "", {"years": years})["ok"]


def test_chosen_years_are_the_years_tested(monkeypatch):
    p = make_panel(days=1100, names=14)  # January 2022 to March 2026
    frames = {s: p.frame(s).assign(adj=p.close[s]) for s in p.symbols}
    frames[prices.INDEX] = frames[scanner.NIFTY_FUND] = pd.DataFrame({k: p.index for k in ("open", "high", "low", "close", "adj")}).assign(volume=0.0)
    monkeypatch.setattr(prices, "load_since_2007", lambda symbols, end, progress=None: {s: frames[s] for s in symbols})
    monkeypatch.setattr(past, "nifty", lambda x: x)
    monkeypatch.setattr(universe, "pick", lambda *a: ([{"symbol": s, "kind": "equity"} for s in p.symbols], 14))
    scanner.run_backtest("penny", 14, "", {"exits": "fixed"}, (2023, 2024))
    b = scanner.last_backtest
    assert b["curve"][0][0] == "2023-01-02" and b["curve"][-1][0] == "2024-12-31" and [y[0] for y in b["years"]] == [2023, 2024]
    assert all("2023-01-01" < t["opened"] and t["closed"] <= "2024-12-31" for t in b["trades"]) and b["cost_pct"] > 0


def test_note_about_older_lists_only_covers_the_days_tested():
    large = past.groups("large", 100)
    close = pd.DataFrame(1.0, index=pd.bdate_range("2017-06-01", "2019-12-31"), columns=["TCS"])
    assert past.coverage(large, close, close.index[close.index >= "2019-01-01"])["by_value"] is False
    assert past.coverage(large, close, close.index)["by_value"] is True

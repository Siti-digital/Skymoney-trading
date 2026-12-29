"""The fee for selling delivery shares is fixed, so a small trade costs far more in percent."""

import pytest

from skymoney import api, config, scanner
from skymoney.broker import costs


def test_small_trades_cost_more_and_the_app_says_from_where_it_gets_better():
    tiny, usual = costs.weigh("equity", "CNC", 700, 10, 12), costs.weigh("equity", "CNC", 50_000, 10, 12)
    assert tiny["pct"] == pytest.approx(2.61, abs=0.02) and usual["pct"] == pytest.approx(0.45, abs=0.01)
    assert tiny["small"] and not usual["heavy"]
    better = costs.weigh("equity", "CNC", tiny["better_from"], 10, 12)
    assert not better["heavy"] and costs.weigh("equity", "CNC", tiny["better_from"] - 200, 10, 12)["heavy"]
    assert tiny["rupees"] == pytest.approx(costs.charges("equity", "BUY", "CNC", 700) + costs.charges("equity", "SELL", "CNC", 700) + 1.4, abs=0.02)


def test_size_is_not_blamed_when_it_is_not_the_reason():
    near = costs.weigh("equity", "CNC", 50_000, 10, 1.0)  # a target 1% away: no size would do
    assert near["heavy"] and not near["small"] and near["better_from"] is None
    day = costs.weigh("equity", "MIS", 5_000, 10, 1.0)  # no fixed fee on the same day
    assert day["heavy"] and not day["small"]
    assert not costs.weigh("equity", "CNC", 0, 10)["heavy"]


PLAN = {"style": "6M", "stop": 90.0, "target": 130.0, "ev_pct": 3.0}
ROW = {"symbol": "ABC", "kind": "equity", "price": 100.0, "owned": False, "action": "BUY", "usual": "6M", "exact": PLAN, "plan": PLAN, "turnover": 1e9, "view": "6M"}


def account_of(monkeypatch, total):
    a = api.Api(allow_power=False)
    monkeypatch.setattr(a, "_capital", lambda: (total, total))
    monkeypatch.setattr(a, "_item", lambda s: {"symbol": s, "kind": "equity", "turnover": 1e9, "close": 100.0})
    return a


def test_a_buy_becomes_a_watch_in_a_tiny_account_and_says_why(monkeypatch):
    big = account_of(monkeypatch, 1_000_000.0)._mine(ROW)
    assert "action" not in big and big["qty"] == 1000 and big["ev_pct"] > PLAN["ev_pct"]
    small = account_of(monkeypatch, 7_000.0)._mine(ROW)
    assert small["action"] == "WATCH" and "too small for this account" in small["why"] and small["ev_pct"] < 3
    assert account_of(monkeypatch, 7_000.0)._mine({**ROW, "action": "WATCH"}) is None
    assert ROW["action"] == "BUY"  # the list, the votes and the scorecard never see it


def test_another_quantity_is_worked_out_again(monkeypatch):
    a = account_of(monkeypatch, 100_000.0)
    sized = a.size("ABC", 100.0, 90.0, False, 130.0)["data"]
    assert sized["qty"] == 100 and sized["cost"]["value"] == 10_000
    typed = a.trade_cost("ABC", 7, 100.0, 130.0)["data"]
    assert typed["small"] and typed["typical_pct"] == pytest.approx(100 * scanner.cost_of("equity"), abs=0.001)
    assert a.trade_cost("ABC", "x", 100.0)["data"] is None
    config.update({"slippage_bps": 0.0})
    assert a.trade_cost("ABC", 7, 100.0, 130.0)["data"]["pct"] < typed["pct"]

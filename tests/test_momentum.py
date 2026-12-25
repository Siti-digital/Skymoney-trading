import time

import pandas as pd
import pytest
from conftest import make_panel

from skymoney import db, momentum
from skymoney.api import Api
from skymoney.backtest import strongest
from skymoney.broker import guard
from skymoney.data import feeds, prices, universe
from skymoney.data.feeds import Quote

LOOK = lambda s: {"symbol": s, "name": s, "kind": "equity", "series": "EQ", "close": 1.0}  # noqa: E731


@pytest.fixture
def world(monkeypatch):
    """60 made-up stocks, with a price feed and calendar the test controls."""
    p = make_panel(days=420, names=60, seed=3)
    w = {"p": p, "end": 400, "quotes": {}, "ahead": 1}
    cut = lambda: prices.Panel(*(getattr(p, f).iloc[:w["end"]] for f in ("open", "high", "low", "close", "volume", "index")))  # noqa: E731

    def load(symbols, *a, **k):
        x, out = cut(), {}
        for s in symbols:
            out[s] = pd.DataFrame({f: x.index for f in ("open", "high", "low", "close")}).assign(volume=0.0) if s == prices.INDEX else x.frame(s)
        return out
    monkeypatch.setattr(universe, "pick", lambda seg, n, sector="": ([LOOK(s) | {"name": s, "sector": "IT"} for s in p.symbols[:50]], 50))
    monkeypatch.setattr(prices, "load_panel", lambda symbols, **k: cut())
    monkeypatch.setattr(prices, "load", load)
    monkeypatch.setattr(feeds, "quotes", lambda items, max_age=None: {i["symbol"]: w["quotes"][i["symbol"]] for i in items if i["symbol"] in w["quotes"]})

    def trade(factor=1.0, only=None, **kw):
        w["ahead"] += 1
        last = p.close.iloc[w["end"] - 1]
        w["quotes"] = {s: Quote(float(last[s]) * factor, float(last[s]), time.time() + w["ahead"], **kw) for s in only or p.symbols}
    w["trade"] = trade
    monkeypatch.setattr(momentum, "nifty", lambda: cut().index)
    return w


def test_picks_are_the_backtests_picks(world):
    momentum.update("small")
    p = world["p"]
    picks = [x["symbol"] for x in momentum.view("small", LOOK)["picks"]]
    p.member = pd.DataFrame({s: s in p.symbols[:50] for s in p.symbols}, index=p.close.index)
    assert picks == [p.symbols[j] for j in strongest(p)(400)] and len(picks) == 10  # a fifth of 50
    assert not set(picks) & set(p.symbols[50:])


def test_orders_wait_for_a_fresh_price_then_spend_equal_amounts(world):
    world["trade"]()
    world["quotes"] = {s: Quote(q.price, q.prev_close, time.time() - 3600) for s, q in world["quotes"].items()}
    momentum.update("small")
    assert momentum.step(LOOK) == 0 and not momentum.lots("small")
    world["trade"]()
    assert momentum.step(LOOK) == 10
    v = momentum.view("small", LOOK)
    assert 0 <= v["cash"] < 0.03 * v["start"] and v["total"] == pytest.approx(v["start"], rel=0.004) and v["total"] < v["start"]
    assert max(x["value"] for x in v["lots"]) < 1.1 * min(x["value"] for x in v["lots"])


def test_no_change_before_21_sessions_then_sales_pay_for_buys(world):
    momentum.update("small")
    world["trade"]()
    momentum.step(LOOK)
    first = {x["symbol"] for x in momentum.lots("small")}
    world["end"] = 420
    with pytest.raises(RuntimeError, match="due in 1 trading day"):
        momentum.update("small")
    p = world["p"]  # one more session, and a different set of leaders
    for f in ("open", "high", "low", "close", "volume"):
        x = getattr(p, f)
        extra = x.iloc[[-1]].set_axis([x.index[-1] + pd.offsets.BDay(1)])
        setattr(p, f, pd.concat([x, extra]))
    p.index = pd.concat([p.index, p.index.iloc[[-1]].set_axis([p.close.index[-1]])])
    world["end"] = 421
    assert any("due" in n for n in momentum.daily())
    momentum.update("small")
    sells = [o["symbol"] for o in momentum.waiting("small") if o["side"] == "SELL"]
    want = {x["symbol"] for x in momentum.view("small", LOOK)["picks"]}
    assert first - want <= set(sells) and first - want
    with pytest.raises(RuntimeError, match="still waiting"):
        momentum.update("small")
    buys = [o["symbol"] for o in momentum.waiting("small") if o["side"] == "BUY"]
    world["trade"](only=buys)
    momentum.step(LOOK)  # sales have no price yet, so most buys must wait rather than shrink
    assert momentum.pot("small")["cash"] >= 0 and any(o["side"] == "BUY" for o in momentum.waiting("small"))
    world["trade"]()
    momentum.step(LOOK)
    assert {x["symbol"] for x in momentum.lots("small")} == want and momentum.pot("small")["cash"] >= 0


def test_money_adds_up(world):
    momentum.update("small")
    world["trade"](1.03)
    momentum.step(LOOK)
    spent = db.one("SELECT SUM(qty*fill+fees) AS x FROM mom_orders WHERE status='FILLED'")["x"]
    assert momentum.pot("small")["cash"] == pytest.approx(1_000_000 - spent)


def test_locked_or_split_shares_are_not_bought(world):
    momentum.update("small")
    world["trade"](1.05, upper=0.01)
    assert momentum.step(LOOK) == 0  # at the upper limit nobody is selling
    world["trade"]()
    a = momentum.waiting("small")[0]["symbol"]
    q = world["quotes"][a]
    world["quotes"][a] = Quote(q.price / 2, q.prev_close / 2, q.ts)
    momentum.step(LOOK)
    assert a not in {x["symbol"] for x in momentum.lots("small")} and len(momentum.lots("small")) == 9


def test_splits_and_dividends_keep_the_value(world):
    momentum.update("small")
    world["trade"]()
    momentum.step(LOOK)
    x = momentum.lots("small")[0]
    cash = momentum.pot("small")["cash"]
    days = pd.DatetimeIndex([x["last_day"], "2030-01-01", "2030-01-02"])
    c = x["last_close"] / 2  # history rescaled after a 2 for 1 split, then a dividend of 1 rupee
    f = pd.DataFrame({k: [c, c, c] for k in ("open", "high", "low", "close")} | {"volume": 1.0, "adj": [c - 1, c - 1, c]}, index=days)
    momentum.settle("small", {x["symbol"]: f})
    y = momentum.lots("small")[0]
    assert y["qty"] == 2 * x["qty"] and y["avg"] == pytest.approx(x["avg"] / 2) and y["last_day"] == "2030-01-02"
    assert momentum.pot("small")["cash"] - cash == pytest.approx(y["qty"], rel=0.02)
    momentum.settle("small", {x["symbol"]: f})  # a second look changes nothing
    assert momentum.lots("small")[0] == y


def test_missed_days_are_filled_in(world):
    momentum.update("small")
    world["trade"]()
    momentum.step(LOOK)
    world["end"] = 405
    momentum.daily()
    momentum.daily()
    curve = momentum.view("small", LOOK)["curve"]
    assert len(curve) == 6 and curve[0][1:] == pytest.approx([1_000_000] * 2)
    last = world["p"].close.iloc[404]
    assert curve[-1][1] == pytest.approx(momentum.pot("small")["cash"] + sum(x["qty"] * last[x["symbol"]] for x in momentum.lots("small")))


def test_pots_are_separate_and_never_touch_the_account(world):
    from skymoney.broker import paper
    before = paper.account()
    momentum.update("small")
    momentum.update("mid")
    world["trade"]()
    momentum.step(LOOK)
    momentum.reset("small")
    assert momentum.pot("small") is None and not momentum.lots("small") and len(momentum.lots("mid")) == 10
    assert paper.account() == before and not paper.positions()


def test_api_guards(world, monkeypatch):
    api = Api()
    assert not api.momentum("large")["ok"] and not api.momentum_reset("small", "yes")["ok"]
    assert api.momentum("small")["data"]["started"] is False
    monkeypatch.setattr(guard, "power_on", lambda: True)
    assert "virtual" in api.momentum_update("small")["error"]


def test_module_has_no_way_to_a_broker():
    from pathlib import Path
    text = Path(momentum.__file__).read_text("utf-8")
    assert "kite" not in text.lower() and "guard" not in text and "paper" not in text

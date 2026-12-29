import ast
import inspect
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from conftest import make_panel

from skymoney import bot, clock, config, db, scanner
from skymoney.analysis import ensemble, fundamentals
from skymoney.api import Api
from skymoney.data import news, prices, universe
from skymoney.data.feeds import Quote

MONDAY = datetime(2026, 12, 28, 10, 0, tzinfo=clock.IST)
ITEM = lambda s: {"symbol": s, "name": s + " Ltd", "kind": "equity", "series": "EQ", "sector": "IT", "isin": "INE" + s, "close": 100.0, "turnover": 5e8, "mcap": 1.0, "listed": ""}  # noqa: E731


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for book in (bot._groups, bot._rows):
        book.clear()
    bot._ask.clear()
    bot._yours = set()
    bot._ready = bot._seen = ()
    monkeypatch.setattr(scanner, "_home", lambda s: "mid" if s.startswith("S") else None)


@pytest.fixture
def told():
    return []


def history(bars, end="2026-12-24"):
    """Finished days of S1, each (open, high, low, close)."""
    days = pd.bdate_range(end=end, periods=len(bars))
    parts = {k: pd.DataFrame({"S1": [float(b[n]) for b in bars]}, index=days) for n, k in enumerate(("open", "high", "low", "close"))}
    return prices.Panel(**parts, volume=parts["close"] * 0 + 1e6, index=pd.Series(25000.0, index=days))


@pytest.fixture
def desk(monkeypatch, told):
    """One share whose votes the test sets, so that only the bot's own rules are tried."""
    d = {"buy": 50, "action": "WATCH", "at": MONDAY}
    bot.add(["S1"])
    g = scanner.Scan()
    g.items, g.mine = {"S1": ITEM("S1")}, ["S1"]
    g.panel = history([(100, 100, 100, 100)] * 5)
    bot._groups["mid"] = g
    path = pd.DataFrame({"S1": [0.0]})

    def row(s, item, quotes, navs, own):
        assert own is None  # the votes are always those of a share nobody holds
        p = {"stop": 90.0, "target": 120.0, "label": "2 to 6 months", "max_days": 120, "ev_pct": 3.0}
        return {"symbol": "S1", "name": "S1 Ltd", "kind": "equity", "price": quotes["S1"].price if quotes else 100.0, "day": 0.0, "buy": d["buy"], "action": d["action"], "action_why": "because",
                "usual": None, "exact": None, "plan": p, "turnover": 5e8, "trend": {}, "lock": {"why": ""}, "news": {"shift": 0}, "owned": False}

    def signals(s, kind):
        s.signals = ensemble.Signals({}, {}, {}, {}, path + d["buy"] / 100, path + 1 - d["buy"] / 100, path, path)
    monkeypatch.setattr(scanner, "_row", row)
    monkeypatch.setattr(scanner, "_signals", signals)
    monkeypatch.setattr(ensemble, "votes", lambda sig, symbol: [{"score": s, "family": "trend", "weight": 1.0} for s in (0.5, -0.5, None)])
    monkeypatch.setattr(clock, "now", lambda: d["at"])

    def quote(price, after=1, prev=100.0, **kw):
        ts = d["at"].timestamp() + after
        return {"S1": Quote(price, prev, ts, **kw), prices.INDEX: Quote(25000.0, 25000.0, ts)}
    tell = lambda text, tone="good": told.append(text)  # noqa: E731

    def candle(buy, action="WATCH", minutes=15, price=100.0, **kw):
        d.update(buy=buy, action=action, at=d["at"] + timedelta(minutes=minutes))
        bot.look(quote(price, -1, **kw), d["at"], True, tell)
    d.update(quote=quote, candle=candle, group=g, tell=tell, pulse=lambda price, after=1, **kw: bot.pulse(quote(price, after, **kw), d["at"], tell))
    return d


line = lambda: bot.view()["rows"][0]  # noqa: E731
signal = lambda: bot.watching()[0]["signal"]  # noqa: E731


# ---------- the day so far ----------

@pytest.mark.parametrize("hour,minute,count", [(9, 0, 0), (9, 15, 0), (9, 29, 0), (9, 30, 1), (12, 0, 11), (15, 15, 24), (15, 29, 24), (15, 30, 25), (18, 0, 25)])
def test_candles_closed(hour, minute, count):
    assert bot.closed(MONDAY.replace(hour=hour, minute=minute)) == count


def test_share_of_the_day_done_only_grows():
    seen = [bot.done(MONDAY.replace(hour=9, minute=15) + timedelta(minutes=m)) for m in range(376)]
    assert seen == sorted(seen) and seen[0] == 0.03 and seen[15] == pytest.approx(bot.DONE[0]) and seen[-1] == 1.0


def test_unfinished_day_is_added_to_finished_ones():
    p = make_panel(days=300, names=10)
    p = prices.Panel(*(getattr(p, f).set_axis(pd.bdate_range(end="2026-12-24", periods=300)) for f in ("open", "high", "low", "close", "volume", "index")))
    a, b, c, d = p.symbols[:4]
    last, at = p.close.iloc[-1], MONDAY.timestamp()
    quotes = {a: Quote(last[a] * 1.02, last[a], at, 1000.0, open=last[a], high=last[a] * 1.01, low=last[a] * 0.99),
              b: Quote(last[b] * 1.02, last[b], at - 4 * 86400), c: Quote(last[c] / 2, last[c] / 2, at), prices.INDEX: Quote(25000.0, 24900.0, at)}
    q = bot.unfinished(p, quotes, MONDAY)
    assert len(q.close) == 301 and q.close.index[-1] == pd.Timestamp("2026-12-28") and q.index.iloc[-1] == 25000.0
    assert q.close[a].iloc[-1] == q.high[a].iloc[-1] == last[a] * 1.02 and q.low[a].iloc[-1] == last[a] * 0.99
    assert q.volume[a].iloc[-1] == pytest.approx(1000 / bot.done(MONDAY))
    quotes[d] = Quote(last[d] * 0.8, last[d] * 0.8, at, 1000.0)
    q = bot.unfinished(p, quotes, MONDAY)
    assert q.close[d].iloc[-1] == last[d]  # one bonus share for every four held, from today
    for s in (b, c):  # an old price, and a split today
        assert q.close[s].iloc[-1] == last[s] and q.volume[s].iloc[-1] == 0
    pd.testing.assert_frame_equal(q.close.iloc[:-1], p.close, check_freq=False)
    assert bot.unfinished(q, quotes, MONDAY) is q  # the finished day has arrived
    quotes[prices.INDEX] = Quote(24900.0, 24900.0, at - 4 * 86400)
    assert bot.unfinished(p, quotes, MONDAY) is p and bot.unfinished(p, {}, MONDAY) is p  # an exchange holiday


def test_votes_with_todays_price_equal_the_engines_own(monkeypatch):
    """The bot must say what an analysis on the same prices would say."""
    p = make_panel(days=420, names=30, seed=5)
    p = prices.Panel(*(getattr(p, f).set_axis(pd.bdate_range(end="2026-12-28", periods=420)) for f in ("open", "high", "low", "close", "volume", "index")))
    before = prices.Panel(*(getattr(p, f).iloc[:-1] for f in ("open", "high", "low", "close", "volume", "index")))
    monkeypatch.setattr(universe, "around", lambda seg, s, n=30: [ITEM(x) for x in p.symbols])
    monkeypatch.setattr(prices, "load_panel", lambda names: before)
    monkeypatch.setattr(fundamentals, "assess_many", lambda items: {i["symbol"]: {"verdict": "Average", "score": 50, "flags": []} for i in items})
    monkeypatch.setattr(news, "for_many", lambda items: {})
    bot.add(p.symbols[:2])
    bot.prepare(date(2026, 12, 25))
    end = MONDAY.replace(hour=15, minute=30)
    quotes = {s: Quote(*(float(x) for x in (p.close[s].iloc[-1], p.close[s].iloc[-2], end.timestamp(), p.volume[s].iloc[-1])), open=float(p.open[s].iloc[-1]), high=float(p.high[s].iloc[-1]), low=float(p.low[s].iloc[-1])) for s in p.symbols}
    quotes[prices.INDEX] = Quote(float(p.index.iloc[-1]), 1.0, end.timestamp())
    bot.look(quotes, end, True)
    whole = ensemble.build(p)
    for s in p.symbols[:2]:
        assert bot._rows[s]["buy"] == ensemble.split_votes(float(whole.bull[s].iloc[-1]), float(whole.bear[s].iloc[-1]))[0]
        assert len(bot.strategies(s)) == 20 and bot._rows[s]["levels"] is None or bot._rows[s]["levels"]["stop"] > 0
    assert [r["symbol"] for r in bot.view()["rows"]] == p.symbols[:2] and all(r["signal"] in ("BUY", "WATCH", "AVOID", "SELL") for r in bot.view()["rows"])


# ---------- when a signal may change ----------

def test_a_signal_changes_only_when_a_candle_closes(desk, told):
    desk["candle"](50)
    assert signal() == "WATCH" and not told
    desk.update(buy=80, action="BUY")
    bot.look(desk["quote"](101.0), desk["at"], False)  # the minute between two candles
    assert signal() == "WATCH" and line()["leaning"] == "BUY" and line()["buy"] == ensemble.split_votes(.8, .2)[0] == 78 and line()["levels"] is None
    desk["candle"](80, "BUY")
    assert signal() == "BUY" and told == ["Live bot: S1 changed from Watch to Buy at ₹100.00"]
    log = db.rows("SELECT * FROM bot_log")
    assert [(x["was"], x["now"], x["buy"]) for x in log] == [("WATCH", "BUY", 80)]


def test_moments_when_signals_may_change():
    day, before = MONDAY.date(), date(2026, 12, 24)
    assert bot.due((), (day, 3)) and bot.due((), (day, -1))  # switched on: catch up
    assert not bot.due((day, 3), (day, 3)) and bot.due((day, 3), (day, 4))
    assert not bot.due((before, -1), (day, 0))  # the first minutes of a day decide nothing
    assert bot.due((day, 0), (day, 1)) and bot.due((day, 24), (day, 25))


# ---------- following a Buy to its end ----------

def test_a_buy_is_followed_to_its_sell(desk, told):
    desk["candle"](50)
    desk["candle"](80, "BUY", price=101.0)
    assert signal() == "BUY" and line()["levels"] == {"price": 101.0, "stop": 90.0, "target": 120.0}
    desk["candle"](70, "WATCH", price=104.0)  # the plan no longer pays at this price, but the votes stand
    assert signal() == "BUY"
    desk["candle"](50)  # votes fell, but not below 35%
    assert signal() == "HOLD" and "28 Dec at ₹101.00" in line()["why"] and len(told) == 1
    desk["candle"](90, "BUY")  # no second Buy while the first is running
    assert signal() == "HOLD" and line()["levels"]["price"] == 101.0
    desk["candle"](30, price=106.05)
    assert signal() == "SELL" and "30%" in line()["why"] and "ended 5.0% higher, before costs" in line()["why"] and line()["levels"] is None
    desk["candle"](90, "BUY")  # not again on the same day
    assert signal() == "SELL" and "ended 5.0% higher" in line()["why"]
    desk["candle"](50, minutes=60 * 24)
    assert signal() == "WATCH"
    desk["candle"](90, "BUY")
    assert signal() == "BUY"
    assert [(x["was"], x["now"]) for x in db.rows("SELECT * FROM bot_log")] == [("WATCH", "BUY"), ("BUY", "HOLD"), ("HOLD", "SELL"), ("SELL", "WATCH"), ("WATCH", "BUY")]


@pytest.mark.parametrize("price,why", [(89.0, "stop of ₹90.00"), (121.0, "target of ₹120.00")])
def test_stop_and_target_act_between_candles(desk, told, price, why):
    desk["candle"](50)
    desk["candle"](80, "BUY")
    desk["pulse"](price, after=-5)  # traded before the Buy
    assert signal() == "BUY"
    desk["pulse"](price, after=60)
    assert signal() == "SELL" and why in line()["why"] and f"at ₹{price:.2f}" in told[-1]
    desk["pulse"](price, after=62)
    assert len(told) == 2 and len(db.rows("SELECT * FROM bot_log")) == 2


def test_the_planned_time_ends_a_buy(desk, monkeypatch):
    desk["candle"](50)
    desk["candle"](80, "BUY")
    monkeypatch.setattr(bot.holding, "sessions_since", lambda at: 120)
    desk["candle"](80, "BUY", price=102.0)
    assert signal() == "SELL" and "120 trading days are over" in line()["why"] and "2.0% higher" in line()["why"]


def test_a_falling_share_says_sell_without_a_buy_before_it(desk):
    desk["candle"](50)
    desk["candle"](20, "SELL")
    assert signal() == "SELL" and line()["why"] == "because" and line()["levels"] is None
    desk["candle"](50)  # that one is for the moment, not the end of a Buy
    assert signal() == "WATCH"


def test_your_own_shares_say_hold_or_sell(desk):
    bot._yours = {"S1"}
    desk["candle"](80, "BUY")
    assert signal() == "HOLD" and "You own it" in line()["why"] and line()["levels"] is None
    desk["candle"](30)
    assert signal() == "SELL"


@pytest.mark.parametrize("bar,why", [((100, 101, 89, 95), "ended 10.0% lower"), ((85, 88, 84, 86), "ended 15.0% lower"), ((100, 125, 99, 110), "ended 20.0% higher"), ((100, 125, 80, 110), "ended 10.0% lower"), ((100, 119, 91, 110), "")])
def test_a_level_reached_while_the_app_was_closed(desk, bar, why):
    desk["candle"](50)
    desk["candle"](80, "BUY")
    day = (100, 130, 50, 100)  # the day of the Buy: what came before it does not count
    desk["group"].panel = history([(100, 100, 100, 100)] * 5 + [day, bar, (110, 111, 109, 110)], end="2026-12-30")
    desk["candle"](60, minutes=60 * 24 * 3, price=110.0, prev=110.0)
    assert (signal() == "SELL" and why in line()["why"]) if why else signal() == "HOLD"


def test_a_bonus_moves_the_levels_and_is_not_a_fall(desk):
    desk["candle"](50)
    desk["candle"](80, "BUY")
    desk["candle"](80, "BUY", minutes=60 * 24, price=50.0, prev=50.0)  # one for one from today: the history still says 100
    desk["pulse"](50.0, prev=50.0)
    assert signal() == "BUY" and line()["price"] == 50.0 and line()["levels"] is None
    desk["group"].panel = history([(50, 50, 50, 50)] * 7, end="2026-12-29")
    desk["candle"](80, "BUY", minutes=60 * 24, price=51.0, prev=50.0)
    assert signal() == "BUY" and line()["levels"] == {"price": 50.0, "stop": 45.0, "target": 60.0}
    desk["pulse"](44.0, prev=50.0)
    assert signal() == "SELL" and "stop of ₹45.00" in line()["why"] and "12.0% lower" in line()["why"]


# ---------- safety ----------

def test_the_bot_cannot_trade():
    """No import in it leads to real orders, whatever mode the app is in."""
    tree = ast.parse(inspect.getsource(bot))
    names = {f"{n.module or ''}.{a.name}" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [n for n in names if any(w in n for w in ("guard", "kite", "paper", "login"))]
    assert not [n for n in names if "broker" in n]
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ("guard", "kite", "place", "confirm", "prepare_order")]
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in ("__import__", "import_module", "eval", "exec")]


def test_a_whole_buy_and_sell_leaves_every_account_alone(desk):
    accounts = ("account", "positions", "orders", "mom_pot", "mom_lots", "mom_orders", "live_plans", "protect")
    before = {t: db.rows(f"SELECT * FROM {t}") for t in accounts}
    desk["candle"](50)
    desk["candle"](80, "BUY")
    desk["pulse"](80.0)
    assert signal() == "SELL" and {t: db.rows(f"SELECT * FROM {t}") for t in accounts} == before


def test_off_by_default_and_needs_live_prices():
    assert config.SPEC["bot_on"][0] is False
    config.update({"feed": "public"})
    assert "live prices" in bot.problem()


def test_the_list_has_limits(desk):
    api = Api()
    assert not api.bot_add([])["ok"] and not api.bot_add("everything")["ok"] and not api.bot_add(["<x>"])["ok"]
    with pytest.raises(ValueError, match="in none of them"):
        bot.add(["X1"])
    with pytest.raises(ValueError, match="at once"):
        bot.add([f"S{n}" for n in range(2, 50)])
    assert bot.add(["S1", "S2", "S2"]) == 1
    desk["candle"](50)
    assert api.bot_remove("S1")["ok"] and [r["symbol"] for r in bot.watching()] == ["S2"] and "S1" not in bot._rows
    desk["candle"](80, "BUY")  # removed while the strategies were running
    assert [r["symbol"] for r in bot.watching()] == ["S2"]


def test_the_ai_comments_on_new_signals_within_a_daily_limit(desk, monkeypatch):
    asked = []
    monkeypatch.setattr(scanner, "opinion", lambda row, s: asked.append(row) or {"summary": "Looks fair"})
    config.update({"ai_enabled": True, "bot_ai": True})
    desk["candle"](50)
    desk["candle"](80, "BUY")
    assert bot.ask_next() and not bot.ask_next() and db.one("SELECT ai FROM bot_log")["ai"] == "Looks fair"
    desk["pulse"](80.0)  # the end of a Buy. To the AI a SELL means a short sale, so it is not told the word
    assert bot.ask_next() and asked[-1]["owned"] is True
    bot._yours = {"S1"}
    desk["candle"](80, minutes=60 * 24)
    desk["candle"](30)  # your own share: the AI must not learn that you hold it
    assert bot.ask_next() and asked[-1]["owned"] is True and len(asked) == 3
    monkeypatch.setattr(bot, "ASKS", 1)
    desk["candle"](80)
    desk["candle"](30)
    assert not bot.ask_next() and len(asked) == 3
    config.update({"bot_ai": False})
    desk["candle"](80)
    desk["candle"](30)
    assert not bot._ask

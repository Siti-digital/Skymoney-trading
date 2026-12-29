"""Shares locked at a daily price limit, and NSE's lists of shares under special watch."""

import time

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import backtest, clock, daytest, db, holding, scanner
from skymoney.analysis import locks
from skymoney.broker import paper
from skymoney.data import feeds, prices, universe, watch
from skymoney.data.prices import Panel
from skymoney.data.feeds import Quote

ITEM = {"symbol": "ABC", "name": "Abc", "kind": "equity", "series": "EQ", "close": 100.0}


def days(*rows):
    """One share from (open, high, low, close) rows."""
    return locks.table(*(np.array([[r[k]] for r in rows], dtype=float) for k in range(4)))


def test_a_fall_to_the_limit_is_a_lock_and_a_quiet_day_is_not():
    t = days((100, 101, 99, 100), (95, 97, 90, 90), (81, 81, 81, 81), (81, 81, 81, 81), (80, 82, 78, 79))
    assert t["down"][:, 0].tolist() == [False, True, True, False, False]
    assert t["stuck_down"][:, 0].tolist() == [False, False, True, False, False]
    assert t["quiet"][:, 0].tolist() == [False, False, False, True, False]


def test_an_ordinary_fall_is_no_lock_and_the_top_works_the_same():
    t = days((100, 101, 99, 100), (99, 99, 92.7, 92.7), (93, 101.97, 93, 101.97), (112.2, 112.2, 112.2, 112.2))
    assert not t["down"].any()
    assert t["up"][:, 0].tolist() == [False, False, True, True] and t["full"][:, 0].tolist() == [False, False, False, True]


def test_a_known_limit_decides_what_counts():
    rows = [np.array([[r[k]] for r in ((100, 100, 100, 100), (99, 99, 95, 95))], dtype=float) for k in range(4)]
    assert locks.table(*rows)["down"][1, 0]
    assert not locks.table(*rows, np.array([20.0]))["down"][1, 0]  # it may fall 20%, so 5% did not stop it
    assert not locks.table(*rows, np.array([0.0]))["down"][1, 0]  # shares with futures have no fixed limit


def test_no_buy_for_five_trading_days_after():
    f = np.zeros((12, 1), bool)
    f[3] = True
    out = locks.no_buy({"down": f, "up": np.roll(f, 6, 0)})
    assert np.flatnonzero(out[:, 0]).tolist() == [3, 4, 5, 6, 7, 9]


def test_the_live_price_at_the_limit_with_and_without_the_exchange_saying_so():
    assert locks.now(Quote(90, 100, 1, upper=110, lower=90)) == "down"
    assert locks.now(Quote(110, 100, 1, upper=110, lower=90)) == "up"
    assert locks.now(Quote(95, 100, 1, upper=110, lower=90)) == ""
    assert locks.now(Quote(90.01, 100, 1), 10) == "down" and locks.now(Quote(95, 100, 1), 10) == ""
    assert locks.now(Quote(80, 100, 1, high=80, low=80)) == "down"  # free prices, limit unknown
    assert locks.now(Quote(100, 100, 1, high=100, low=100)) == ""
    assert not locks.stuck(Quote(90, 100, 1, upper=110, lower=90, bids=[[90, 5]]), "SELL")  # somebody does buy


# ---------- TEST orders wait ----------

@pytest.fixture
def desk(monkeypatch):
    state = {"q": Quote(100, 100, time.time() + 1, upper=110, lower=90)}
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {"ABC": state["q"]} if items else {})
    monkeypatch.setattr(clock, "is_session_time", lambda at=None: False)
    state["go"] = lambda price, **k: (state.update(q=Quote(price, 100, state["q"].ts + 5, upper=110, lower=90, **k)), paper.step(lambda s: ITEM))[1]
    return state


def order(n=-1):
    return db.rows("SELECT * FROM orders ORDER BY id")[n]


def test_a_stop_at_the_lower_limit_waits_and_sells_on_the_next_free_price(desk):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 95, 120)
    desk["go"](100)
    desk["go"](90)
    desk["go"](90)
    assert paper.positions()[0]["qty"] == 10 and len(db.rows("SELECT id FROM orders")) == 2
    assert order()["status"] == "PENDING" and "lower daily limit" in order()["note"] and order()["note"].startswith("Stop loss hit")
    desk["go"](92)
    assert not paper.positions() and order()["status"] == "FILLED" and order()["fill"] < 92
    assert order()["note"] == "Stop loss hit, after waiting while it was locked"


def test_a_buy_at_the_upper_limit_waits(desk):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", None, None)
    desk["go"](110)
    assert not paper.positions() and "upper daily limit" in order()["note"]
    desk["go"](109)
    assert paper.positions() and order()["note"] == "Filled, after waiting while it was locked"


def test_after_a_break_no_stop_is_filled_on_a_locked_day(monkeypatch, desk):
    paper.place(ITEM, "BUY", 10, "MARKET", None, "CNC", 95, 120)
    desk["go"](100)
    born = pd.Timestamp(clock.now().date()) - pd.Timedelta(days=9)
    with db.tx() as c:
        c.execute("UPDATE positions SET checked=?", (born.timestamp(),))
    index = pd.DatetimeIndex([born + pd.Timedelta(days=k) for k in range(4)])
    f = pd.DataFrame({"open": [100, 90, 81, 85.0], "high": [100, 90, 81, 88.0], "low": [100, 90, 81, 84.0], "close": [100, 90, 81, 86.0], "volume": 1.0}, index)
    monkeypatch.setattr(prices, "load", lambda s, **k: {"ABC": f.iloc[:3]})
    assert paper.catch_up() == 1 and paper.positions() and order()["status"] == "PENDING"
    monkeypatch.setattr(prices, "load", lambda s, **k: {"ABC": f})
    assert paper.catch_up() == 1 and not paper.positions()
    done = db.one("SELECT * FROM orders WHERE side='SELL' AND status='FILLED'")
    assert done["fill"] == pytest.approx(85, rel=0.01) and "locked" in done["note"]


# ---------- the backtest ----------

def test_the_backtest_cannot_sell_on_a_locked_day():
    p = make_panel(days=400, names=3)
    for x in (p.open, p.high, p.low, p.close):
        x.iloc[:, 0] = np.linspace(100, 110, 400)
    p.high.iloc[:, 0] += 1
    p.low.iloc[:, 0] -= 1
    fall = float(p.close.iloc[269, 0])
    for k in range(3):  # three days locked, each 20% lower, then free again
        fall *= 0.8
        for x in (p.open, p.high, p.low, p.close):
            x.iloc[270 + k, 0] = fall
    for x, more in ((p.open, 0), (p.high, 1), (p.low, -1), (p.close, 0)):
        x.iloc[273:, 0] = fall * 0.9 + more
    score = pd.DataFrame(0.5, p.close.index, p.close.columns)
    score.iloc[:269, 0] = 0.9
    rules = backtest.Rules(slippage_bps=0, enter=0.7, max_days=300, target_r=50)
    old, new = (backtest.run(p, score, backtest.replace(rules, limits=on))["trades"][0] for on in (False, True))
    assert old["closed"] == p.close.index[270].date().isoformat() and old["exit"] == pytest.approx(p.close.iloc[270, 0], rel=0.01)
    assert new["closed"] == p.close.index[273].date().isoformat() and new["exit"] == pytest.approx(fall * 0.9, rel=0.01) and new["why"] == "Stop loss"


def test_a_candle_that_stands_still_at_the_limit_is_shut():
    c = np.array([[95.0], [90.0], [90.0]])
    low, high = daytest.shut(np.array([[96.0], [92.0], [90.0]]), np.array([[94.0], [90.0], [90.0]]), c, np.array([100.0]))
    assert low[:, 0].tolist() == [False, False, True] and not high.any()


# ---------- verdict, watch lists and the bell ----------

def row(**k):
    return {"lock": {"why": ""}, "view": "1D", "same_day": True} | k


def test_a_buy_is_held_back_with_the_reason():
    assert scanner._held_back(row(), "BUY", "x") == ("BUY", "x")
    assert scanner._held_back(row(lock={"why": "locked"}), "BUY", "x") == ("WATCH", "locked")
    assert scanner._held_back(row(lock={"why": "locked"}), "ADD", "x") == ("HOLD", "locked")
    assert scanner._held_back(row(same_day=False), "BUY", "x")[0] == "WATCH"
    assert scanner._held_back(row(same_day=False, view="6M"), "BUY", "x")[0] == "BUY"
    assert scanner._held_back(row(lock={"why": "locked"}), "SELL", "x") == ("SELL", "x")


def test_the_words_of_a_lock():
    found = {"down": "2026-12-28", "ago": 0, "up": False, "quiet": 0}
    assert "28 December" in locks.about(found, "")["why"] and locks.about(found, None)["now"] == "down"
    assert locks.about({"down": None, "ago": None, "up": True, "quiet": 0}, "")["why"] == ""  # it trades freely again now
    assert "upper" in locks.about({"down": None, "ago": None, "up": True, "quiet": 0}, None)["why"]


def lists(monkeypatch, day, rows, bands):
    monkeypatch.setattr(watch, "_kept", {"lists": (time.monotonic(), {"day": day, "rows": rows}), "bands": (time.monotonic(), {"day": clock.now().date().isoformat(), "rows": bands})})


def test_a_share_under_special_watch(monkeypatch):
    today = clock.now().date().isoformat()
    lists(monkeypatch, today, {"HUB": {"ASM": 1}, "BIG": {"ASM short": 1}, "SMALL": {"ASM short": 1}}, {"HUB": 10.0, "BIG": 0.0, "SMALL": 20.0, "OK": 20.0})
    assert not watch.of("HUB")["same_day"] and "stage 1" in watch.words(watch.of("HUB")) and "10%" in watch.words(watch.of("HUB"))
    assert watch.of("BIG")["same_day"] and not watch.of("SMALL")["same_day"]
    assert watch.of("OK") == {"lists": [], "band": 20.0, "same_day": True, "day": today, "problem": ""} and not watch.of("OK", "BE")["same_day"]


def test_an_old_or_missing_list_says_so(monkeypatch):
    lists(monkeypatch, "2020-01-01", {"HUB": {"ASM": 1}}, {})
    assert watch.of("HUB")["lists"] == [] and "too old" in watch.of("HUB")["problem"]
    lists(monkeypatch, "", {}, {})
    assert "could not be read" in watch.of("HUB")["problem"]


def test_reading_nses_files(monkeypatch):
    head = "Symbol,Series,GSM,Long_Term_Additional_Surveillance_Measure (Long Term ASM),Short_Term_Additional_Surveillance_Measure (Short Term ASM),ESM\n"
    body = head + "HUB,EQ,100,1,100,100\nOLD,EQ,0,100,100,2\n" + "".join(f"X{i},EQ,100,100,100,100\n" for i in range(1200))
    bands = "Symbol,Series,Security Name,Band,Remarks\nHUB,EQ,Hub,10,-\nBIG,EQ,Big,No Band,-\n" + "".join(f"X{i},EQ,x,20,-\n" for i in range(1200))
    monkeypatch.setattr(watch, "get", lambda url, **k: (bands if "sec_list" in url else body).encode())
    assert watch._read_lists()["rows"] == {"HUB": {"ASM": 1}, "OLD": {"GSM": 0, "ESM": 2}}
    found = watch._read_bands()["rows"]
    assert found["HUB"] == 10 and found["BIG"] == 0


def test_the_bell_rings_once_a_day_and_never_sells(desk):
    rang = []
    now = time.time()
    quotes = {"ABC": Quote(90, 100, now, upper=110, lower=90), "UP": Quote(110, 100, now, upper=110, lower=90)}
    held = {"ABC": (10, "TEST"), "UP": (5, "TEST")}
    assert holding.locked(held, quotes, lambda *a: rang.append(a)) == 1 and holding.locked(held, quotes, lambda *a: rang.append(a)) == 0
    assert "ABC" in rang[0][0] and not db.rows("SELECT * FROM orders")
    assert holding.locked({"UP": (-5, "TEST")}, quotes, lambda *a: rang.append(a)) == 1  # a short sale is caught at the top

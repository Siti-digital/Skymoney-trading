"""The scorecard keeps promises as they were made and follows them on real days."""
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from skymoney import clock, db, scorecard
from skymoney.data import prices

DAYS = pd.bdate_range("2026-01-05", periods=40)
NIFTY = pd.Series(np.linspace(20000, 20390, 40), DAYS)


def bars(closes, high=None, low=None):
    c = np.array(closes, dtype=float)
    f = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=DAYS[:len(c)])
    for col, extra in (("high", high), ("low", low)):
        for day, v in (extra or {}).items():
            f.loc[DAYS[day], col] = v
    return f


def promise(**kw):
    evening = datetime(2026, 1, 5, 18, 0, tzinfo=clock.IST).timestamp()
    return {"id": 1, "segment": "large", "symbol": "S0", "at": evening, "day": "2026-01-05", "base": 100.0, "price": 100.0, "stop": 90.0, "target": 120.0, "days": 10,
            "cost": 0.004, "nifty": 20000.0, "p_target": .5, "p_stop": .2, "ev": 2.0, "status": "open", "ended": None, "result": None, "nifty_result": None, "path": {}} | kw


def test_each_ending():
    hit = scorecard.follow(promise(), bars([100] * 5, high={3: 121}), NIFTY)
    assert (hit["status"], hit["ended"], hit["result"]) == ("target", "2026-01-08", 19.6) and hit["nifty_result"] == pytest.approx(0.15)
    both = scorecard.follow(promise(), bars([100] * 5, high={3: 121}, low={3: 89}), NIFTY)
    assert (both["status"], both["result"]) == ("stop", -10.4)
    gap = scorecard.follow(promise(), bars([100, 100, 84]), NIFTY)
    assert (gap["status"], gap["result"]) == ("stop", -16.4)  # opened below the stop, so it sold there
    late = scorecard.follow(promise(), bars([100] * 10 + [105] * 5), NIFTY)
    assert (late["status"], late["ended"], late["result"], len(late["path"])) == ("time", "2026-01-19", 4.6, 10)
    running = scorecard.follow(promise(), bars([100, 101, 103]), NIFTY[:3])
    assert running["status"] == "open" and list(running["path"].values()) == [.6, 2.6]
    assert scorecard.follow(promise(), bars([100, 95]), NIFTY)["status"] == "gone"


def test_hours_before_the_promise_do_not_count():
    noon = datetime(2026, 1, 6, 12, 0, tzinfo=clock.IST).timestamp()
    f = bars([100, 100, 100], low={1: 80})  # it fell to 80 on the morning of the 6th
    assert scorecard.follow(promise(at=noon), f, NIFTY[:3])["status"] == "open"
    assert scorecard.follow(promise(), f, NIFTY[:3])["status"] == "stop"


def test_a_split_does_not_look_like_a_crash():
    out = scorecard.follow(promise(), bars([50, 51, 52]), NIFTY[:3])  # one share became two, and the history was rewritten
    assert out["status"] == "open" and list(out["path"].values()) == [1.6, 3.6]


def rows(p, count=12):
    made = lambda n: {"stop": 1.0, "target": 1e6, "max_days": 126, "p_target": .5, "p_stop": .2, "ev_pct": 2.0 + n}  # noqa: E731
    return [{"symbol": s, "name": s, "top": n if n <= 10 else None, "usual": "6M", "exact": made(1), "plan": made(0), "price": float(p.close[s].iloc[-1])} for n, s in enumerate(p.symbols[:count], 1)]


def test_only_the_strongest_are_written_down_and_only_once():
    p = make_panel(days=60)
    assert scorecard.record("large", rows(p), p, .004) == 10 and scorecard.record("large", rows(p), p, .004) == 0
    assert scorecard.record("penny", rows(p), p, .004) == 0
    kept = db.rows("SELECT * FROM promises")
    assert len(kept) == 10 and all(x["ev"] == 3.0 and x["days"] == 126 and x["status"] == "open" for x in kept)  # the plan on offer is the exact one


def test_a_day_passes(monkeypatch):
    p = make_panel(days=60)
    scorecard.record("large", rows(p, 3), p, .004)
    with db.tx() as c:
        c.execute("UPDATE promises SET day=?, at=?, base=?, price=?, stop=?, target=? WHERE symbol='S1'",
                  (str(p.close.index[40].date()), time.time() - 1e8, *(float(p.close["S1"].iloc[40]) * k for k in (1, 1, .99, 1.01))))
    monkeypatch.setattr(prices, "load_panel", lambda names: p)
    assert scorecard.daily() == []
    v = scorecard.view()
    assert v["all"]["made"] == 3 and v["all"]["done"] == 1 and v["state"] == "early" and v["rows"][-1]["symbol"] == "S1"  # the oldest comes last
    done = next(x for x in v["rows"] if x["symbol"] == "S1")
    assert done["end"] in scorecard.ENDS.values() and done["result"] is not None and scorecard.board["state"] == "early"


def test_the_account_takes_ten_at_a_time_and_compounds():
    many = [promise(id=n, path={"2026-01-06": 10.0}) for n in range(1, 15)]
    assert scorecard.book(many) == [["2026-01-06", 110.0]]
    first = promise(id=1, ended="2026-01-06", path={"2026-01-06": 50.0})
    second = promise(id=2, day="2026-01-06", at=first["at"] + 86400, path={"2026-01-07": 50.0})
    assert scorecard.book([first, second])[-1] == ["2026-01-07", 110.25]


def ended(result, ev, n=40, seed=1):
    noise = np.random.default_rng(seed).normal(0, 8, n)
    return [promise(id=i, ev=ev, status="time", ended="2026-01-06", result=float(x), nifty_result=0.0, path={"2026-01-06": 0.0}, full=True) for i, x in enumerate(result + noise - noise.mean())]


def test_a_gap_beyond_luck_says_pause():
    good, bad, few = scorecard.judge(ended(1.0, 2.0)), scorecard.judge(ended(-6.0, 2.0)), scorecard.judge(ended(-6.0, 2.0, 20))
    none = scorecard.judge([])
    assert not good["short"] and bad["short"] and not few["short"]
    assert scorecard.verdict({"large": good}, good, 0)[0] == "good"
    state, why = scorecard.verdict({"large": bad}, bad, 0)
    assert state == "pause" and "too wide for bad luck" in why
    assert scorecard.verdict({"large": few}, few, 0)[0] == "early" and scorecard.verdict({"large": none}, none, 0)[0] == "early"


def test_deep_falls_and_how_a_pause_ends():
    calm = scorecard.judge([])
    ask = lambda fall, before="early": scorecard.verdict({"large": calm}, calm, fall, before)[0]  # noqa: E731
    assert [ask(x) for x in (10, 22, 31)] == ["early", "careful", "pause"]
    assert ask(22, "pause") == "pause" and ask(19, "pause") == "early"
    assert scorecard.below_best([100, 130, 91, 104]) == (20.0, 30.0) and scorecard.below_best([]) == (0.0, 0.0)


def test_stricter_advice_is_told_once(monkeypatch):
    with db.tx() as c:
        c.executemany("INSERT INTO equity VALUES(?,?)", [("2026-01-05", 100.0), ("2026-01-06", 65.0)])
    text, = scorecard.daily()
    assert "TEST account is 35% below" in text and scorecard.board["state"] == "pause"
    assert scorecard.daily() == []


def test_it_only_gives_advice():
    code = Path(scorecard.__file__).read_text("utf-8")
    assert not {"guard", "kite", "paper", "broker"} & set(vars(scorecard)) and "place_" not in code and "import guard" not in code


def test_one_failed_day_is_tried_again(monkeypatch):
    calls = []

    class Stop:
        def wait(self, seconds):
            return len(calls) >= 2

    def broken():
        calls.append(clock.now())
        raise OSError
    monkeypatch.setattr(scorecard, "daily", broken)
    at = iter(range(0, 10**6, 700))
    monkeypatch.setattr(scorecard.time, "time", lambda: next(at))
    scorecard.loop(Stop(), lambda *a: None)
    assert len(calls) == 2 and calls[1] - calls[0] < timedelta(seconds=30)

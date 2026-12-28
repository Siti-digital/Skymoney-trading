"""The order book: worked examples from the guide, bad data, and what it must never do."""

import ast
import time
from datetime import datetime
from pathlib import Path

import pytest

from skymoney import clock, db
from skymoney.data.feeds import Quote
from skymoney.microstructure import features, recorder

ROOT = Path(__file__).resolve().parents[1] / "skymoney" / "microstructure"


def book(bids=((100.0, 500), (99.9, 1500), (99.8, 2500)), asks=((100.1, 1000), (100.2, 1200), (100.3, 1600)), age=0.0, **kw):
    now = time.time() - age
    return Quote(100.0, 99.0, now, 1.0, [list(x) for x in bids], [list(x) for x in asks], **({"book_ts": now, "got": now} | kw))


@pytest.fixture(autouse=True)
def clean():
    recorder.reset()
    yield
    recorder.reset()


def test_the_worked_examples_of_the_guide():
    m = features.measure(book())
    assert m["mid"] == pytest.approx(100.05) and m["spread"] == pytest.approx(0.10) and m["spread_bps"] == pytest.approx(10, abs=0.01)
    assert m["micro"] == pytest.approx(100.0333, abs=1e-3)  # nearer the thinner side
    assert m["bids"] == 4500 and m["asks"] == 3800 and 100 * m["lean_five"] == pytest.approx(8.43, abs=0.01)
    paid = features.walk([[100.0, 100], [100.1, 200]], 250)
    assert paid["average"] == pytest.approx(100.06) and paid["worst"] == 100.1 and paid["missing"] == 0
    assert features.walk([[100.0, 100]], 250) == {"filled": 100, "missing": 150, "average": 100.0, "worst": 100.0}
    assert features.walk([], 10)["average"] is None


@pytest.mark.parametrize("q,word", [
    (None, "No price"),
    (book(bids=(), asks=()), "no order book"),
    (book(asks=()), "offering shares"),
    (book(bids=()), "offering to buy"),
    (book(bids=((100.1, 5),)), "not below"),  # locked
    (book(bids=((100.5, 5),)), "not below"),  # crossed
    (book(bids=((100.0, 0), (99.9, 5))), "makes no sense"),
    (book(bids=((float("nan"), 5),)), "makes no sense"),
    (book(bids=((-1.0, 5),)), "makes no sense"),
    (book(asks=((100.2, 5), (100.1, 5))), "out of order"),
    (book(age=60), "too old"),
    (book(got=0.0), "too old"),
    (book(book_ts=time.time() - 120, got=time.time()), "too old"),  # it was already old when it came
    (book(book_ts=time.time() + 300, got=time.time()), "clock"),
])
def test_a_bad_book_is_called_unavailable_and_never_guessed(q, word):
    assert word in features.problem(q, time.time())


def test_a_good_book_with_few_levels_is_used_as_it_is():
    q = book(bids=((100.0, 5),), asks=((100.1, 5),))
    assert features.problem(q, time.time()) == "" and features.measure(q)["levels"] == 1


def test_an_entry_waits_for_a_fair_moment():
    now, ask = time.time(), dict(side="BUY", qty=100, limit=100.3, now=time.time(), usual=None, before=None, widest=50)
    assert features.ready(book(), **ask) == (True, "")
    assert "wider than your limit" in features.ready(book(asks=((101.0, 5000),)), **{**ask, "limit": 102})[1]
    usual = {"n": 200, "spread": 3.0, "spread_high": 4.0}
    assert "much wider than its usual" in features.ready(book(), **{**ask, "usual": usual})[1]
    assert features.ready(book(), **{**ask, "usual": {**usual, "n": 5}})[0]  # too little history to say what is usual
    assert "too few" in features.ready(book(), **{**ask, "qty": 3000})[1]
    assert "inside the approved price range" in features.ready(book(), **{**ask, "limit": 100.0})[1]
    before = features.measure(book(bids=((98.9, 50),), asks=((99.0, 50),)))
    assert "jumped" in features.ready(book(), **{**ask, "before": before})[1]
    assert "too old" in features.ready(book(age=60), **ask)[1]
    assert features.ready(book(), "SELL", 100, 99.8, now, None, None, 50) == (True, "")


def test_only_newer_and_different_pictures_are_taken_in():
    now = time.time()
    assert recorder.see("ABC", book()) is None  # nobody asked for it
    recorder.want("ABC")
    assert recorder.see("ABC", book(book_ts=now, got=now))
    assert recorder.see("ABC", book(book_ts=now + 1, got=now)) is None  # the same levels again
    assert recorder.see("ABC", book(bids=((99.9, 7),), book_ts=now - 1, got=now)) is None  # late
    assert recorder.see("ABC", book(bids=((99.9, 7),), book_ts=now + 1, got=now))
    assert recorder.see("ABC", book(bids=((100.5, 7),), book_ts=now + 2, got=now)) is None  # crossed


def test_minutes_become_what_is_usual_and_old_ones_go(monkeypatch):
    start = datetime(2026, 12, 28, 10, 0, tzinfo=clock.IST).timestamp()
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(start + 3600, clock.IST))
    monkeypatch.setattr(time, "time", lambda: start + 3600)
    for minute in range(40):
        recorder._write("ABC", int(start // 60) + minute, [features.measure(book(got=start, book_ts=start))])
    found = recorder.usual("ABC")
    assert found["n"] == 40 and found["spread"] == pytest.approx(10, abs=0.01)
    assert len(recorder.five("ABC")) == 8
    recorder._write("ABC", int(start // 60) - 20 * 1440, [features.measure(book(got=start, book_ts=start))])
    monkeypatch.setattr(recorder, "_pruned", 0.0)
    recorder.tidy(start + 86400)
    assert db.one("SELECT COUNT(*) AS n FROM book_minutes")["n"] == 40
    assert db.one("SELECT minutes, spread FROM book_days WHERE symbol='ABC'") == {"minutes": 40, "spread": pytest.approx(10, abs=0.01)}


def test_the_panel_explains_a_missing_book_and_speaks_plainly(monkeypatch):
    monkeypatch.setattr(clock, "is_session_time", lambda at=None: False)
    assert "while the market is open" in recorder.view("ABC", None)["why"]
    monkeypatch.setattr(clock, "is_session_time", lambda at=None: True)
    assert "too old" in recorder.view("ABC", book(age=99))["why"]
    seen = recorder.view("ABC", book(), 250)
    assert seen["bids"][0] == [100.0, 500] and len(seen["asks"]) == 3 and (seen["bids_total"], seen["asks_total"]) == (4500, 3800)
    assert seen["ok"] and seen["buy"]["average"] == pytest.approx(100.1) and seen["sell"]["filled"] == 250
    said = " ".join(features.notes(features.measure(book()), {"n": 99, "spread": 2.0, "depth": 1e9}, {"pressure": 0.5, "spread_bps": 9})).lower()
    assert "times its usual" in said and not any(w in said for w in ("institution", "hft", "spoof", "smart money", "will rise", "will fall"))


def test_cost_is_measured_against_the_price_before_the_order():
    assert recorder.cost("BUY", 100.10, 100.05) == pytest.approx(5.0, abs=0.1)
    assert recorder.cost("SELL", 100.10, 100.05) == pytest.approx(-5.0, abs=0.1)
    assert recorder.cost("BUY", 100.0, 0) is None


def test_it_has_no_way_to_reach_an_order_or_a_signal():
    for f in ROOT.glob("*.py"):
        names = {a.name for n in ast.walk(ast.parse(f.read_text("utf-8"))) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        assert names <= {"annotations", "math", "logging", "threading", "time", "datetime", "clock", "db", "features"}, f.name


def test_the_stream_keeps_the_time_of_the_book_apart_from_the_last_trade(monkeypatch):
    from skymoney.data import feeds
    from skymoney.data.stream import Tick
    heard = []
    monkeypatch.setattr(feeds, "listeners", [lambda s, q: heard.append((s, q.book_ts, q.ts)), lambda s, q: 1 / 0])
    feeds._streamed("ABC", Tick(100.0, 50.0, 99.0, bids=[[100.0, 5]], asks=[[100.1, 5]], sent=80.0))
    assert heard == [("ABC", 80.0, 50.0)]  # and a broken listener stops nothing
    feeds.reset()

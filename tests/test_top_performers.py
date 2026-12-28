"""Analyse on the Top performers page: only those shares are judged, each beside its own neighbours."""

import time

import pytest

from skymoney import config, movers, scanner
from skymoney.api import Api
from skymoney.broker import guard
from skymoney.data import feeds, news, universe


@pytest.fixture
def market(monkeypatch, panel):
    """Shares S0 to S11 are mid caps, except S10 and S11, which are small caps. NEW1 is in no section."""
    names = list(panel.close.columns)
    items = [{"symbol": s, "name": f"{s} Ltd", "isin": f"IN{s}", "sector": "IT", "kind": "equity", "series": "EQ", "close": float(panel.close[s].iloc[-1]), "turnover": 9e8, "mcap": 1e11, "listed": ""} for s in names]
    homes, asked = {s: "small" if s in ("S10", "S11") else "mid" for s in names}, {"panels": [], "accounts": []}
    monkeypatch.setattr(scanner, "_home", homes.get)
    monkeypatch.setattr(universe, "around", lambda seg, symbol, count=30: [dict(i) for i in items])
    monkeypatch.setattr(scanner, "lesson", lambda seg, say=None, tick=None, view="6M": None)
    monkeypatch.setattr(scanner.prices, "load_panel", lambda symbols, **k: asked["panels"].append(symbols) or panel)
    monkeypatch.setattr(scanner.fundamentals, "assess_many", lambda items, progress=None: asked["accounts"].extend(i["symbol"] for i in items) or {i["symbol"]: {"verdict": "Strong", "score": 80, "flags": [], "pillars": {}, "metrics": []} for i in items})
    monkeypatch.setattr(universe, "learn_sectors", lambda found: None)
    monkeypatch.setattr(news, "for_many", lambda items: {})
    monkeypatch.setattr(feeds, "quotes", lambda items, *a, **k: {})
    monkeypatch.setattr(scanner, "current", scanner.Scan())
    monkeypatch.setattr(scanner.job, "stopping", False)
    config.update({"futures": 500})
    yield asked
    scanner.beside.clear()
    scanner.board_notes.clear()
    scanner.board.update(at=0.0, missed=[])


def test_only_the_listed_shares_are_judged_and_the_section_on_screen_stays(market):
    before = scanner.current
    scanner.scan_movers(["S1", "S10", "S1", "NEW1"], {})
    assert set(scanner.beside) == {"S1", "S10"} and sorted(market["accounts"]) == ["S1", "S10"]
    assert scanner.beside["S1"][1].segment == "mid" and scanner.beside["S10"][1].segment == "small"
    assert all(len(p) == 12 for p in market["panels"])  # their neighbours are the company they are compared with
    assert scanner.board["missed"] == ["NEW1"] and scanner.current is before
    assert all(r["top"] is None for r, _ in scanner.beside.values())  # not ranked against a whole section
    d = scanner.detail("S10", True)
    assert d["board"] and d["row"]["symbol"] == "S10" and d["plans"] and d["votes"]
    with pytest.raises(ValueError):
        scanner.detail("S10")  # the section on screen never judged it


def test_shares_outside_every_section_are_refused(market):
    with pytest.raises(RuntimeError, match="section"):
        scanner.scan_movers(["NEW1"], {})


def test_the_newest_verdict_is_shown_and_says_where_it_came_from(market):
    scanner.scan_movers(["S1"], {})
    word = scanner.beside["S1"][0]["action"]
    scanner.current.rows, scanner.current.at = [{"symbol": "S1", "action": "AVOID"}, {"symbol": "S2", "action": "BUY"}], time.time() + 5
    assert scanner.verdicts() == {"S1": ("AVOID", "section"), "S2": ("BUY", "section")}
    scanner.current.at = 1.0
    assert scanner.verdicts() == {"S1": (word, "board"), "S2": ("BUY", "section")}


def test_the_button_sends_exactly_what_is_on_the_page(market, monkeypatch):
    row = lambda s: {"symbol": s, "name": s, "price": 1.0, "day": 1.0, "turnover": 1.0, "locked": ""}  # noqa: E731
    both = {"day": "2026-12-24", "live": False, "up": [row(f"S{n}") for n in range(12)], "down": [row("NEW1")]}
    monkeypatch.setattr(movers, "view", lambda: {"at": 1.0, "live": False, "today": both, "before": None, "note": "", "error": "", "every": 300, "chosen": 300, "show": 10})
    sent, views = [], []
    monkeypatch.setattr(scanner, "scan_movers", lambda names, owned, view: sent.append(names) or views.append(view))
    monkeypatch.setattr(scanner, "warm_ai", lambda on_board: None)
    monkeypatch.setattr(scanner.job, "start", lambda kind, work: work() or 1)
    monkeypatch.setattr(guard, "_power", False)
    api = Api()
    monkeypatch.setattr(api, "_owned", dict)
    assert api.analyse_movers()["ok"]
    assert sent == [[f"S{n}" for n in range(10)] + ["NEW1"]]  # ten are shown, so ten are analysed
    assert views == ["6M"] and api.movers()["data"]["checked"]["at"] == 0.0


def test_a_big_move_the_votes_cannot_know_about_is_said(market, monkeypatch):
    last = {}
    monkeypatch.setattr(scanner, "_live_price", lambda item, quotes, f: (last.setdefault(item["symbol"], float(f["close"].iloc[-1])) * (0.8 if item["symbol"] == "S1" else 1.01), 0.0))
    scanner.scan_movers(["S1", "S2"], {})
    said = {s: [w for w in r["warnings"] if "the votes know" in w] for s, (r, _) in scanner.beside.items()}
    assert "It fell 20%" in said["S1"][0] and said["S2"] == []

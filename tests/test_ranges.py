"""The mood of the engine, and votes made on the candles of the chosen holding time."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_top_performers import market  # noqa: F401

from skymoney import clock, config, db, scanner
from skymoney.analysis import ensemble, plan, ranges
from skymoney.api import Api
from skymoney.data import bars, prices


def short_panel(items, minutes, per_day, progress=None, sessions=60, seed=4):
    """Random candles stamped like real ones."""
    days = pd.bdate_range(end="2026-12-28", periods=sessions)
    index = pd.DatetimeIndex([d + pd.Timedelta(minutes=555 + minutes * k) for d in days for k in range(per_day)])
    p = make_panel(days=len(index), names=len(items), seed=seed, drift=0.0)
    parts = {k: getattr(p, k).set_axis(index).set_axis([i["symbol"] for i in items], axis=1) for k in prices.FIELDS}
    return prices.Panel(**parts, index=p.index.set_axis(index))


@pytest.fixture
def short(market, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(bars, "panel", lambda items, minutes, per_day, progress=None, past=False: asked.append(minutes) or short_panel(items, minutes, per_day))
    monkeypatch.setattr(bars, "age", lambda p: 0.1)
    yield asked
    scanner.ranged.clear()
    scanner.ranged_notes.clear()


# ---------- ranges ----------

def test_every_holding_time_has_one_range():
    assert set(ranges.OF) == set(plan.EVERY)
    assert [ranges.of(k) for k in ("1D", "1W", "1M", "3M", "6M", "1Y", None)] == ["1D", "1W", "1M", "3M", "6M", "6M", "6M"]
    assert ranges.RANGES[ranges.LONG].ahead == ensemble.HORIZON and ranges.RANGES["1D"].ahead == 25
    assert config.get("mood") == "long" and ranges.MOODS["long"] == ranges.LONG


def test_the_long_range_votes_as_it_always_did(panel):
    a, b = ensemble.build(panel), ensemble.build(panel, ahead=ranges.RANGES["6M"].ahead)
    pd.testing.assert_frame_equal(a.composite, b.composite)
    assert ensemble.calibrate(panel, a, 0.003).pack() == ensemble.calibrate(panel, b, 0.003, ahead=10).pack()


@pytest.mark.parametrize("ahead", [25, 126])
def test_track_records_never_use_what_had_not_happened_yet(ahead):
    p = make_panel(days=900)
    cut = 700
    early = prices.Panel(**{k: getattr(p, k).iloc[:cut] for k in prices.FIELDS}, index=p.index.iloc[:cut])
    a, b = ensemble.build(p, ahead=ahead), ensemble.build(early, ahead=ahead)
    for k in a.weights:
        np.testing.assert_allclose(a.weights[k][:cut - 1], b.weights[k][:-1])


# ---------- candles ----------

def candles(day="2026-12-28", minutes=15, count=25):
    index = pd.date_range(f"{day} 09:15", periods=count, freq=f"{minutes}min")
    c = np.arange(100.0, 100 + count)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c + 0.5, "volume": 10.0}, index=index)


def at(monkeypatch, text):
    monkeypatch.setattr(clock, "now", lambda: datetime.fromisoformat(text).replace(tzinfo=clock.IST))


def test_larger_candles_are_counted_from_the_opening_bell():
    f = candles()
    half_hour, half_day = bars.group(f, 30), bars.group(candles(minutes=60, count=7), 180)
    assert len(half_hour) == 13 and half_hour.index[1].strftime("%H:%M") == "09:45"
    assert half_hour["open"].iloc[1] == f["open"].iloc[2] and half_hour["close"].iloc[1] == f["close"].iloc[3] and half_hour["volume"].iloc[0] == 20
    assert [t.strftime("%H:%M") for t in half_day.index] == ["09:15", "12:15"] and half_day["volume"].tolist() == [30, 40]


def test_a_candle_counts_only_when_it_is_over(monkeypatch):
    at(monkeypatch, "2026-12-28T11:20")
    assert bars._finished(candles(), 15, 0).index[-1].strftime("%H:%M") == "11:00"
    assert bars._finished(candles(), 15, bars.LATE).index[-1].strftime("%H:%M") == "10:45"  # Yahoo is 15 minutes behind
    assert bars._whole(bars.group(bars._finished(candles(), 15, 0), 30), 30).index[-1].strftime("%H:%M") == "10:45"
    assert bars._whole(bars.group(candles(minutes=60, count=2), 180), 180).empty
    at(monkeypatch, "2026-12-28T15:31")
    assert len(bars._finished(candles(minutes=60, count=7), 60, 0)) == 7  # the last hourly candle is only 15 minutes long


def test_saved_candles_are_kept_joined_and_dropped_after_a_split(monkeypatch):
    at(monkeypatch, "2026-12-28T18:00")
    old, new = candles("2026-12-24"), pd.concat([candles("2026-12-24"), candles("2026-12-28")]).iloc[10:]
    assert len(bars._join(old, new)) == 50 and bars._join(old, new).index.is_monotonic_increasing
    halved = new.assign(**{k: new[k] / 2 for k in ("open", "high", "low", "close")})
    assert len(bars._join(old, halved)) == len(halved)
    calls = []
    monkeypatch.setattr(bars, "_download", lambda symbols, minutes: calls.append(symbols) or {"AAA": candles()})
    first = bars.load(["AAA", "GONE"], 15)
    again = bars.load(["AAA", "GONE"], 15)
    assert calls == [["AAA", "GONE"]] and set(first) == set(again) == {"AAA"}
    pd.testing.assert_frame_equal(first["AAA"], again["AAA"], check_freq=False, check_index_type=False)


def test_an_old_copy_is_used_when_the_download_fails(monkeypatch):
    bars._save("AAA", 15, candles("2026-12-24"))
    at(monkeypatch, "2027-01-05T18:00")
    monkeypatch.setattr(bars, "_settled", lambda now=None: 9e12)

    def broken(symbols, minutes):
        raise OSError("offline")
    monkeypatch.setattr(bars, "_download", broken)
    assert len(bars.load(["AAA"], 15)["AAA"]) == 25


def test_a_share_without_candles_gets_no_vote(monkeypatch):
    items = [{"symbol": s, "kind": "equity"} for s in ("AAA", "NONE")]
    monkeypatch.setattr(bars, "load", lambda symbols, minutes, progress=None, past=False: {s: candles() for s in symbols if s != "NONE"})
    p = bars.panel(items, 15, 25)
    assert list(p.close.columns) == ["AAA", "NONE"] and p.close["NONE"].isna().all()
    assert pd.isna(ensemble.build(p, {}, 25).bull["NONE"].iloc[-1])


# ---------- analysis ----------

def test_the_same_share_can_differ_between_ranges_and_the_screen_is_kept(short):
    before = scanner.current
    for view in ("1D", "1M", "6M"):
        scanner.analyse_range("S1", view, {})
        row, s = scanner.ranged["S1", view]
        assert row["view"] == s.view == view and row["buy"] + row["sell"] == 100 and row["top"] is None
        d = scanner.detail("S1", False, view)
        assert d["view"]["key"] == view and d["asked"] == view and view in d["ready"] and len(d["votes"]) == 20
    assert short == [15, 60] and scanner.current is before  # daily candles need no short ones
    assert len({tuple(v["score"] for v in scanner.detail("S1", False, k)["votes"]) for k in ("1D", "1M", "6M")}) == 3


def test_accounts_do_not_depend_on_the_range(short):
    found = [scanner.analyse_range("S1", v, {}) or scanner.ranged["S1", v][0] for v in ("1D", "6M")]
    assert found[0]["health"] == found[1]["health"] and found[0]["health_score"] == found[1]["health_score"]


def test_votes_for_a_day_claim_nothing_about_months(short, monkeypatch):
    scanner.analyse_range("S1", "1D", {})
    row, s = scanner.ranged["S1", "1D"]
    edges = {}
    real = plan.make_all
    monkeypatch.setattr(plan, "make_all", lambda f, sym, price, edge, cost, zones, paths, keys, day: edges.update(dict.fromkeys(keys, edge)) or real(f, sym, price, edge, cost, zones, paths, keys, day))
    monkeypatch.setattr(scanner, "_lead", lambda s, symbol: 0.01)
    s.plans.clear()
    scanner._all_plans("S1", s, row)
    assert {k for k, e in edges.items() if e} == {"intraday", "1D"} and edges["6M"] == 0.0


def test_a_lead_is_spread_over_its_own_days():
    s = scanner.Scan()
    s.calib = ensemble.Calibration(np.array([0.0]), np.array([0.5, 0.5]), np.array([0.0, 0.002]), 0.5, 1000, np.array([-0.001, 0.001]))
    s.signals = type("X", (), {"composite": pd.DataFrame({"A": [0.4]})})()
    lead = {}
    for s.view in ("1D", "3M", "6M"):
        lead[s.view] = scanner._lead(s, "A")
    assert lead == pytest.approx({"1D": 0.01, "3M": 0.001 * 10 / 63, "6M": 0.001})


def row(**k):
    base = {"view": "1D", "health": "Strong", "turnover": 9e8, "buy": 30, "sell": 70, "short": None, "exact": None, "plan": None, "owned": False, "kind": "equity", "sector": "IT",
            "atr_pct": 2, "usual": "1D", "style_why": "votes", "trend": {"erratic": True}}
    return base | k


def test_the_short_word_follows_the_votes():
    p = {"ev_pct": -0.4}
    assert scanner._action(row())[0] == "SELL"
    assert scanner._action(row(buy=40, sell=60))[0] == scanner._action(row(buy=60, sell=40, plan=p))[0] == "WATCH"
    assert scanner._action(row(buy=70, sell=30, plan=p))[0] == "BUY"
    assert scanner._action(row(health="Weak", turnover=1e6, buy=90, sell=10, plan=p))[0] == "AVOID"


def test_a_short_buy_that_costs_eat_says_so(short, monkeypatch):
    monkeypatch.setattr(ensemble, "split_votes", lambda bull, bear: (90, 10))
    monkeypatch.setattr(scanner, "cost_of", lambda kind, product="CNC": 0.05)
    scanner.analyse_range("S1", "1D", {})
    r = scanner.ranged["S1", "1D"][0]
    assert r["action"] == "BUY" and any("After costs" in w for w in r["warnings"])


def test_sell_votes_reach_a_share_you_own(short, monkeypatch):
    build = ensemble.build

    def gloomy(*a, **k):
        sig = build(*a, **k)
        sig.bull.iloc[-1], sig.bear.iloc[-1], sig.hold.iloc[-1] = 0.05, 0.9, 0.05
        return sig
    monkeypatch.setattr(ensemble, "build", gloomy)
    scanner.analyse_range("S1", "1D", {"S1": {"avg": 1.0, "qty": 10}})
    r = scanner.ranged["S1", "1D"][0]
    assert r["owned"] and r["action"] == "SELL" and r["sell"] > 60


def test_a_new_analysis_drops_older_ones_of_the_same_share(short):
    scanner.analyse_range("S1", "1D", {})
    scanner.scan_movers(["S1"], {}, "1D")
    assert ("S1", "1D") not in scanner.ranged and scanner.beside["S1"][0]["view"] == "1D"


# ---------- the mood ----------

@pytest.mark.parametrize("mood, view", [("long", "6M"), ("intraday", "1D")])
def test_the_mood_decides_what_analyse_reads(monkeypatch, mood, view):
    config.update({"mood": mood})
    seen = []
    monkeypatch.setattr(scanner, "scan", lambda *a, view="?", **k: seen.append(a[5] if len(a) > 5 else view))
    monkeypatch.setattr(scanner, "warm_ai", lambda: None)
    monkeypatch.setattr(scanner.job, "start", lambda kind, work: work() or 1)
    api = Api()
    monkeypatch.setattr(api, "_owned", dict)
    assert api.scan("mid", 50)["ok"] and api.analyse_one("mid", "S1")["ok"] and seen == [view, view]


def test_a_section_in_intraday_mood_is_ranked_and_promised_for_one_day(short, monkeypatch, panel):  # noqa: F811
    items = scanner.universe.around("mid", "S1")
    monkeypatch.setattr(scanner.universe, "pick", lambda *a: (items, len(items)))
    monkeypatch.setattr(ensemble, "split_votes", lambda bull, bear: (90, 10))
    s = scanner.build("mid", 12, "", {}, view="1D")
    assert len(s.rows) == 12 and any(r["top"] for r in s.rows) and {r["period"] for r in s.rows if r["plan"]} == {"intraday"}
    kept = db.rows("SELECT * FROM promises")
    assert kept and {(x["view"], x["days"]) for x in kept} == {("1D", 1)}


def test_unknown_ranges_are_refused():
    api = Api()
    assert not api.analyse_range("S1", "7X")["ok"] and not api.detail("S1", False, "7X")["ok"]

"""Section lists, Fetch Market, search, indices and the market clock."""
import io
import time
import zipfile
from datetime import date, datetime

import pandas as pd
import pytest

from skymoney import clock, config, db, scanner
from skymoney.api import Api, _count, _market
from skymoney.data import feeds, indices, prices, universe
from skymoney.net import NetError


def row(close=100.0, prev=100.0, series="EQ", turnover=1e7):
    return {"series": series, "open": close, "high": close, "low": close, "close": close, "prev": prev, "volume": 1e5, "turnover": turnover, "delivery": 50.0}


@pytest.fixture
def market(monkeypatch):
    m = {"listed": {f"S{i:03}": {"name": f"Company {i}", "isin": f"IN{i}", "listed": "01-JAN-2010"} for i in range(300)}, "fail": False}

    def listed():
        if m["fail"]:
            raise NetError("offline")
        return m["listed"]
    monkeypatch.setattr(universe, "listed_equities", listed)
    monkeypatch.setattr(universe, "market_caps", lambda: {s: 1e12 - int(s[1:]) * 1e9 if s != "S900" else 5e12 for s in m["listed"]})
    monkeypatch.setattr(universe, "latest_bhav", lambda: {"day": "2026-12-23", "rows": {f"{s}|EQ": row(close=5 if int(s[1:]) % 50 == 0 else 100, prev=80) for s in m["listed"]}})
    monkeypatch.setattr(universe, "etf_list", dict)
    monkeypatch.setattr(universe, "_industry_map", dict)
    monkeypatch.setattr(universe, "_sector_tags", dict)
    monkeypatch.setattr(universe, "classify", lambda *a: False)
    monkeypatch.setattr("skymoney.data.funds.members", list)
    monkeypatch.setattr(indices, "names", lambda: ["Nifty 50", "BSE SENSEX"])
    monkeypatch.setattr(db, "refresh_from", 0.0)
    return m


def test_size_sections_cover_every_company_once(market):
    groups = {s: [r["symbol"] for r in universe.members(s)] for s in universe.SIZE}
    assert [len(g) for g in groups.values()] == [100, 150, 50]
    assert sorted(sum(groups.values(), [])) == sorted(market["listed"])


def test_fetch_market_reports_a_new_ipo_and_a_delisting(market):
    universe.refresh()
    market["listed"]["S900"] = {"name": "New IPO", "isin": "IN900", "listed": "23-DEC-2026"}
    del market["listed"]["S299"]
    out = {s["key"]: s for s in universe.refresh()["sections"]}
    assert [x["symbol"] for x in out["all"]["added"]] == ["S900"] and [x["symbol"] for x in out["all"]["left"]] == ["S299"]
    assert out["large"]["added"][0]["symbol"] == "S900" and out["large"]["left"][0]["symbol"] == "S099"  # the newcomer pushes one down
    assert out["small"]["now"] == 50


def test_refresh_ignores_saved_copies_but_falls_back_to_them(monkeypatch):
    monkeypatch.setattr(db, "refresh_from", 0.0)
    universe.stale.clear()
    assert universe._cached("k", 24, lambda: 1) == 1
    assert universe._cached("k", 24, lambda: 2) == 1
    time.sleep(0.02)
    db.refresh_from = time.time()
    assert universe._cached("k", 24, lambda: 3) == 3
    time.sleep(0.02)
    db.refresh_from = time.time()

    def broken():
        raise NetError("offline")
    assert universe._cached("k", 24, broken) == 3 and "k" in universe.stale


def test_neighbours_always_include_the_stock(market):
    for s in ("S250", "S275", "S299"):
        found = [r["symbol"] for r in universe.around("small", s)]
        assert s in found and len(found) == 30
    with pytest.raises(ValueError):
        universe.around("large", "S299")


def test_search_ranks_exact_matches_first(market):
    api = Api(allow_power=False)
    assert api.search("s007")["data"][0]["symbol"] == "S007"
    assert api.search("sensex")["data"][0]["kind"] == "index"
    assert api.search("company 12")["data"][0]["name"] == "Company 12"
    assert api.search("   ")["data"] == [] and api.search("nothing here")["data"] == []
    assert len(api.search("company")["data"]) == 12


def test_listing_shows_prices_before_any_analysis(market):
    out = Api(allow_power=False).listing("mid")["data"]["rows"]
    assert len(out) == 150 and out[1]["day"] == 25.0 and "buy" not in out[0]
    assert not Api(allow_power=False).listing("nope")["ok"]


@pytest.mark.parametrize("bad", [0, -5, 10_001, "50", True, None, float("nan")])
def test_bad_counts_are_refused(bad):
    with pytest.raises(ValueError):
        _count(bad)


def test_counts_have_no_200_limit():
    assert _count(2363) == 2363 and _count(3) == 10


def test_a_holiday_shows_as_closed(monkeypatch):
    now = datetime(2026, 12, 25, 11, 0, tzinfo=clock.IST)  # Christmas, a Friday
    monkeypatch.setattr(clock, "now", lambda: now)
    quote = lambda *d: feeds.Quote(1, 1, datetime(*d, tzinfo=clock.IST).timestamp())  # noqa: E731
    assert _market(quote(2026, 12, 24, 15, 29))["market"] == "Closed"
    assert _market(quote(2026, 12, 25, 10, 58))["market"] == "Open"


def test_stop_ends_a_job():
    job = scanner.Job()

    def work():
        for i in range(1000):
            job.tick(i, 1000)
            time.sleep(0.01)
    job.start("scan", work)
    job.stop()
    time.sleep(0.2)
    s = job.snapshot()
    assert not s["running"] and s["stopped"] and not s["error"]


def test_kite_prices_are_checked_before_switching(monkeypatch):
    feed = feeds.FEEDS["kite"]
    monkeypatch.setattr(feed, "ready", lambda: "")

    def no_data(items):
        raise NetError("This Zerodha key has no price data.")
    monkeypatch.setattr(feed, "quotes", no_data)
    out = Api(allow_power=False).save_settings({"feed": "kite"})
    assert not out["ok"] and "no price data" in out["error"] and config.get("feed") == "public"


def test_index_names_are_checked(market):
    assert not Api(allow_power=False).index_detail("Nifty 9999")["ok"]
    assert len({i["symbol"] for i in indices.LIVE}) == len(indices.LIVE) == 48


def _bars(days):
    return pd.DataFrame({f: 100.0 for f in prices.FIELDS}, index=days)


def test_a_day_missing_from_nifty_is_not_lost_for_every_stock(monkeypatch):
    days = pd.DatetimeIndex(["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"])
    frames = {prices.INDEX: _bars(days.delete(2)), "A": _bars(days), "B": _bars(days)}
    monkeypatch.setattr(indices, "nifty_bar", lambda d: [1.0, 2.0, 1.0, 2.0, 0.0])
    prices._fill_index(frames)
    assert list(frames[prices.INDEX].index) == list(days) and frames[prices.INDEX].loc["2026-12-22", "close"] == 2.0


def test_a_phantom_holiday_bar_is_not_added(monkeypatch):
    days = pd.DatetimeIndex(["2026-01-14", "2026-01-15", "2026-01-16"])
    frames = {prices.INDEX: _bars(days.delete(1)), "A": _bars(days)}
    monkeypatch.setattr(indices, "nifty_bar", lambda d: None)
    prices._fill_index(frames)
    assert len(frames[prices.INDEX]) == 2


def test_official_close_replaces_the_last_tick(monkeypatch):
    monkeypatch.setattr(indices, "_memo", (time.time(), ("2026-12-23", {"nifty 50": [25526.0, 0.24, None, None, None]})))
    quote = lambda *d: feeds.Quote(25460, 25446, datetime(*d, tzinfo=clock.IST).timestamp())  # noqa: E731
    assert indices.settled(indices.NIFTY, quote(2026, 12, 23, 15, 29)) == (25526.0, 0.24, "2026-12-23")
    price, day, _ = indices.settled(indices.NIFTY, quote(2026, 12, 24, 11, 0))
    assert price == 25460 and day == pytest.approx(100 * (25460 / 25526 - 1))


HEAD = "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, CLOSE_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, DELIV_PER\n"


@pytest.fixture
def nse(monkeypatch):
    """NSE's archive on Christmas Day: yesterday's prices under today's name, and no size file."""
    files, asked = {"25122026": "24-Dec-2026", "24122026": "24-Dec-2026", "23122026": "23-Dec-2026"}, []
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as z:
        z.writestr("mcap24122026.csv", "Symbol,Market Cap(Rs.)\nINFY,5000\n")

    def get(url, **kw):
        asked.append(url)
        for name, inside in files.items():
            if url.endswith(f"sec_bhavdata_full_{name}.csv"):
                return (HEAD + f"INFY, EQ, {inside}, 1106.00, 1100, 1110, 1080, 1083.50, 1000, 10, 50\n").encode()
        if url.endswith("PR241226.zip"):
            return zipped.getvalue()
        raise NetError("nsearchives.nseindia.com answered 404", 404)
    monkeypatch.setattr(universe, "get", get)
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 25, 17, 30, tzinfo=clock.IST))
    monkeypatch.setattr(db, "refresh_from", 0.0)
    return files, asked


def test_a_holiday_file_with_old_prices_is_not_taken_for_a_new_day(nse):
    files, asked = nse
    assert universe.latest_bhav()["day"] == "2026-12-24"
    assert universe.day_file(date(2026, 12, 25)) is None
    assert universe.day_file(date(2026, 12, 23))["INFY|EQ"]["close"] == 1083.5
    assert universe.market_caps() == {"INFY": 5000.0}


def test_a_late_file_is_looked_for_again(nse):
    files, asked = nse
    universe.latest_bhav()
    count = len(asked)
    universe.latest_bhav()
    assert len(asked) == count  # not on every call
    files["25122026"] = "25-Dec-2026"  # it was an ordinary day after all, and the real file came later
    with db.tx() as c:
        c.execute("UPDATE cache SET at=at-2000 WHERE key LIKE 'nse_file:%'")
    assert universe.latest_bhav()["day"] == "2026-12-24"  # answers at once with the old file
    universe._looking[1].join(5)
    assert universe.latest_bhav()["day"] == "2026-12-25"  # and has the new one a moment later
    assert universe.market_caps() == {"INFY": 5000.0}  # the size file is later still
    count = len(asked)
    with db.tx() as c:
        c.execute("UPDATE cache SET at=at-2000 WHERE key LIKE 'nse_file:%'")
    universe.latest_bhav()
    assert len(asked) == count  # today's own file is final

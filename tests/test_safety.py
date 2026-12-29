import json
import re
from pathlib import Path

import pytest

from skymoney import brain, config, net, vault
from skymoney.analysis import fundamentals, income
from skymoney.api import Api
from skymoney.data import funds, universe

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("url", [
    "http://api.kite.trade/orders", "https://api.kite.trade.evil.com/", "https://evil.com/?api.kite.trade", "https://api.kite.trade@evil.com/",
    "https://api.kite.trade:8443/", "file:///etc/passwd", "https://127.0.0.1/"])
def test_only_known_hosts(url):
    with pytest.raises(net.NetError, match="Blocked"):
        net.get(url)


@pytest.mark.parametrize("change", [
    {"risk_per_trade_pct": 50}, {"risk_per_trade_pct": float("nan")}, {"power_max_order": "lots"}, {"feed": "other"}, {"ai_model": "a b;c"},
    {"ai_enabled": "yes"}, {"nonsense": 1}])
def test_settings_reject_bad_values(change):
    with pytest.raises(ValueError):
        config.update(change)


def test_damaged_settings_file_falls_back(tmp_path):
    (tmp_path / "settings.json").write_text('{"risk_per_trade_pct": 999, "penny_price": 15}')
    assert config.get("risk_per_trade_pct") == 1.0 and config.get("penny_price") == 15


def test_keys_never_reach_disk(tmp_path):
    vault.put("kite_api_secret", "SECRETVALUE123456")
    config.update({"penny_price": 10})
    assert not any(b"SECRETVALUE" in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())


def test_screen_state_never_contains_keys(monkeypatch):
    vault.put("kite_api_key", "KEYVALUE12345678")
    vault.put("kite_api_secret", "SECRETVALUE123456")
    vault.put("upstox_token", "TOKENVALUE1234567890")
    text = json.dumps(Api()._connections())
    assert not any(x in text for x in ("KEYVALUE", "SECRETVALUE", "TOKENVALUE"))


@pytest.mark.parametrize("call", [
    ("detail", "../../etc"), ("detail", "<script>"), ("scan", "large", 0, ""), ("scan", "x", 50, ""), ("scan", "large", 1e9, ""), ("quote", None),
    ("open_link", "http://evil.com", ""), ("open_link", "screener", "A/../../x"), ("open_link", "cdsl", ""), ("save_key", "upstox_token", "short"),
    ("save_key", "other", "x" * 40), ("backtest", "large", 50, "", {"evil": 1}), ("test_reset", "yes"), ("power", True, "POWER")])
def test_bridge_refuses_bad_input(call, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    r = getattr(Api(allow_power=False), call[0])(*call[1:])
    assert r["ok"] is False and r["error"] and not opened


def test_ai_answers_are_boxed_in(monkeypatch):
    class Reply:
        status_code = 200

        def json(self):
            return {"message": {"content": json.dumps({"summary": "x" * 9000, "for": ["a"] * 50, "against": [], "news_tone": "MOON", "tilt": 900, "stop_option": 77, "target_option": -4})}}
    monkeypatch.setattr(brain.requests, "post", lambda *a, **k: Reply())
    out = brain.explain({}, [90.0], [110.0])
    assert out["tilt"] == 5 and out["stop"] is None and out["target"] is None and len(out["summary"]) <= 600 and len(out["for"]) == 3 and out["news_tone"] == "none"


def test_page_never_builds_html_from_text():
    code = "".join((ROOT / "skymoney/ui" / f).read_text("utf-8") for f in ("app.js", "charts.js", "automation.js"))
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", code)


def test_only_the_guard_places_real_orders():
    for f in (ROOT / "skymoney").rglob("*.py"):
        if f.name not in ("guard.py", "kite.py"):
            assert not re.search(r"place_order\(|place_exit_gtt\(", f.read_text("utf-8")), f


def test_amfi_columns_are_found_by_name():
    now = b"Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date\n\nOpen Ended Schemes(Equity Scheme - Mid Cap Fund)\n\n1;INF1;-;Fund A;Direct Plan;Growth;12.5;22-Dec-2026\n"
    old = b"Scheme Code;Scheme Name;Plan;Option;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Net Asset Value;Date\n1;Fund A;Direct Plan;Growth;INF1;;10.0;22-Dec-2025\n"
    a, b = funds._parse(now)[0], funds._parse(old)[0]
    assert (a["nav"], a["isin"], a["category"]) == (12.5, "INF1", "Equity Scheme - Mid Cap Fund") and (b["nav"], b["name"]) == (10.0, "Fund A")


def test_bond_yield_against_known_values():
    assert income._ytm(100, 7.0, 10) == pytest.approx(0.07, abs=1e-6)
    assert income._ytm(95, 7.0, 10) > 0.07 > income._ytm(105, 7.0, 10)


def test_health_verdicts():
    def facts(**kw):
        base = {"info": {"returnOnEquity": 0.24, "trailingPE": 22, "sector": "Industrials"}, "years": ["2026-03-31"], "sales": [200, 170, 145, 120],
                "ebit": [44, 36, 30, 24], "profit": [30, 25, 21, 17], "interest": [1, 1, 1, 1], "gross": [80, 66, 55, 45], "assets": [180, 160, 140, 120],
                "equity": [130, 110, 90, 75], "debt": [10, 12, 14, 15], "cur_assets": [90, 80, 70, 60], "cur_liab": [30, 30, 28, 25], "shares": [10, 10, 10, 10],
                "ltd": [5, 6, 7, 8], "ocf": [33, 26, 22, 18], "fcf": [20, 16, 13, 10]}
        return base | kw
    assert fundamentals.assess(facts())["verdict"] == "Strong"
    assert fundamentals.assess(facts(profit=[-10, -5, 2, 3], ebit=[-5, 0, 4, 5], debt=[300, 250, 200, 150]))["verdict"] == "Weak"
    assert fundamentals.assess(None)["verdict"] == "Unknown"


def test_bond_names():
    assert universe.bond_name("754GS2036", "GS") == "Government of India 7.54% 2036"
    assert income.bond_facts("SGBDE31III", 13000)["type"] == "gold"


class Ring:
    def __init__(self, stuck):
        self.kept, self.stuck = {}, stuck

    def get_password(self, _, name):
        return self.kept.get(name)

    def set_password(self, _, name, value):
        self.kept[name] = value

    def delete_password(self, _, name):
        if self.stuck:
            raise OSError("locked")
        del self.kept[name]


@pytest.mark.parametrize("stuck", [False, True])
def test_a_key_that_was_not_deleted_is_reported(monkeypatch, stuck):
    ring = Ring(stuck)
    monkeypatch.setattr(vault, "_backend", lambda: ring)
    for name in ("kite_api_key", "kite_api_secret"):
        vault.put(name, "K" * 16)
    out = Api(allow_power=False).forget_key("kite")
    assert out["ok"] is (not stuck)
    assert vault.get("kite_api_secret") is None
    assert bool(ring.kept) is stuck


def test_the_page_never_needs_eval():
    from pathlib import Path

    import skymoney
    root = Path(skymoney.__file__).parent
    text = "".join((root / "ui" / f).read_text("utf-8") for f in ("app.js", "charts.js", "automation.js", "index.html"))
    assert "eval(" not in text and "innerHTML" not in text and "unsafe-" not in text
    app = (root / "app.py").read_text("utf-8")
    assert "unsafe-" not in app and "without_eval(window)" in app


def test_the_window_library_still_matches_our_replacement():
    """If an update renames these parts, the bridge fix would silently stop working."""
    from pathlib import Path

    webview = pytest.importorskip("webview")
    api = (Path(webview.__file__).parent / "js" / "api.js").read_text("utf-8")
    for part in ("_createApi: function", "_returnValuesCallbacks", "_checkValue: function (funcName, resolve, reject, id)", "_jsApiCallback: function (funcName, params, id)"):
        assert part in api


def test_money_is_written_the_indian_way():
    from skymoney.money import rupees
    assert [rupees(x) for x in (0, 999, 2000, 99999.6, 999735.4, 12345678)] == ["₹0", "₹999", "₹2,000", "₹1,00,000", "₹9,99,735", "₹1,23,45,678"]
    assert rupees(1234567.891, 2) == "₹12,34,567.89" and rupees(-1500.5, 2) == "−₹1,500.50" and rupees(-0.001) == "₹0"


def test_the_linux_file_carries_every_file_undamaged():
    """Line endings are changed in text only. In a compressed file that would destroy it."""
    import importlib.util
    import io
    import tarfile
    spec = importlib.util.spec_from_file_location("build_linux", ROOT / "tools" / "build_linux.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    with tarfile.open(fileobj=io.BytesIO(build.payload()), mode="r:gz") as tar:
        packed = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
    for f in (p for p in (ROOT / "skymoney").rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        mine, theirs = f.read_bytes(), packed[f.relative_to(ROOT).as_posix()]
        assert theirs == (mine.replace(b"\r\n", b"\n") if f.suffix in build.TEXT else mine), f

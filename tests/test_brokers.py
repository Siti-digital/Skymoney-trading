import time

import pytest

from skymoney import config, db, vault
from skymoney.broker import guard, kite, login, paper
from skymoney.data import feeds
from skymoney.data.feeds import Quote

ITEM = {"symbol": "ABC", "name": "ABC Ltd", "isin": "INE000A01000", "kind": "equity", "series": "EQ", "close": 100.0, "turnover": 1e9, "sector": "IT"}


@pytest.fixture
def market(monkeypatch):
    """A fake price feed the test can move."""
    now = {"q": Quote(100.0, 99.0, time.time() - 3600)}
    monkeypatch.setattr(feeds, "quotes", lambda items, max_age=None: {i["symbol"]: now["q"] for i in items})

    def move(price, ago=-1.0):
        now["moves"] = now.get("moves", 0) + 1  # Windows' clock can stand still between two moves
        now["q"] = Quote(price, 99.0, time.time() - ago + 0.001 * now["moves"])
    return move


def buy(qty=100, **kw):
    args = {"kind": "MARKET", "limit": None, "product": "CNC", "stop": 95.0, "target": 110.0} | kw
    return paper.place(ITEM, "BUY", qty, args["kind"], args["limit"], args["product"], args["stop"], args["target"])


def step():
    return paper.step(lambda s: ITEM)


def test_order_never_fills_on_an_old_price(market):
    buy()
    assert step() == 0 and not paper.positions()
    market(101.0)
    assert step() == 1
    assert paper.positions()[0]["avg"] == pytest.approx(101 * 1.001)


def test_round_trip_cash_adds_up(market):
    buy()
    market(100.0)
    step()
    market(111.0)
    step()
    assert not paper.positions()
    sale = db.one("SELECT * FROM orders WHERE side='SELL'")
    assert sale["note"] == "Target hit"
    assert paper.account()["cash"] == pytest.approx(1_000_000 + sale["pnl"], abs=0.02)


def test_stop_loss_uses_the_real_price_not_the_stop(market):
    buy()
    market(100.0)
    step()
    market(90.0)
    step()
    assert db.one("SELECT fill FROM orders WHERE side='SELL'")["fill"] == pytest.approx(90 * 0.999)


def test_partial_sale_keeps_the_rest(market):
    buy(qty=9)
    market(100.0)
    step()
    paper.place(ITEM, "SELL", 3, "MARKET", None, "CNC", None, None)
    market(105.0)
    step()
    assert paper.positions()[0]["qty"] == 6


@pytest.mark.parametrize("bad", [
    {"qty": 0}, {"qty": -5}, {"qty": 1.5}, {"qty": float("nan")}, {"qty": 50_000}, {"stop": 120.0}, {"target": 90.0},
    {"stop": float("inf")}, {"kind": "LIMIT", "limit": 1.0}, {"kind": "LIMIT", "limit": None}, {"product": "NRML"}])
def test_bad_test_orders_are_refused(market, bad):
    with pytest.raises(paper.OrderError):
        buy(**bad)


def test_cannot_sell_what_you_do_not_hold(market):
    with pytest.raises(paper.OrderError):
        paper.place(ITEM, "SELL", 1, "MARKET", None, "CNC", None, None)
    buy(qty=10)
    market(100.0)
    step()
    paper.place(ITEM, "SELL", 10, "MARKET", None, "CNC", None, None)
    with pytest.raises(paper.OrderError):
        paper.place(ITEM, "SELL", 1, "MARKET", None, "CNC", None, None)


def test_waiting_orders_reserve_cash(market):
    buy(qty=6000)
    with pytest.raises(paper.OrderError):
        buy(qty=6000)


# ---------- real money ----------

BLANK = {"tradingsymbol": "ABC", "exchange": "NSE", "product": "MIS", "variety": "regular", "order_type": "LIMIT", "quantity": 10, "filled_quantity": 0, "tag": ""}


@pytest.fixture
def zerodha(monkeypatch):
    """Zerodha replaced by a recorder. Nothing here can reach the real one."""
    calls = []
    state = {"funds": 100_000.0, "day_pnl": 0.0, "holdings": [], "positions": [], "orders": []}
    monkeypatch.setattr(kite, "connected", lambda: True)
    monkeypatch.setattr(kite, "funds", lambda: {"available": state["funds"]})
    monkeypatch.setattr(kite, "day_pnl", lambda: state["day_pnl"])
    monkeypatch.setattr(kite, "holdings", lambda: state["holdings"])
    monkeypatch.setattr(kite, "positions", lambda: state["positions"])
    monkeypatch.setattr(kite, "orders", lambda: [BLANK | o for o in state["orders"]])
    monkeypatch.setattr(kite, "intraday", lambda: {p["tradingsymbol"]: p["qty"] for p in state["positions"] if p["product"] == "MIS"})
    monkeypatch.setattr(kite, "instruments", lambda: {"ABC": {"tick": 0.05, "token": 1, "lot": 1}})
    monkeypatch.setattr(kite, "place_order", lambda *a, **k: calls.append(("order", a, k)) or "OID1")
    monkeypatch.setattr(kite, "place_exit_gtt", lambda *a, **k: calls.append(("gtt", a)) or 7)
    monkeypatch.setattr(kite, "cancel_order", lambda *a: calls.append(("cancel", a)))
    monkeypatch.setattr(guard, "_first_pass", False)
    guard.set_power(False)
    state["calls"] = calls
    yield state
    guard.set_power(False)


FRESH = lambda: Quote(100.0, 99.0, time.time())  # noqa: E731


def prepare(**kw):
    a = {"item": ITEM, "side": "BUY", "qty": 10, "order_type": "LIMIT", "limit": 100.0, "product": "CNC", "stop": 95.0, "target": 110.0, "quote": FRESH()} | kw
    return guard.prepare(**a)


def test_real_orders_are_impossible_in_test_mode(zerodha):
    with pytest.raises(guard.GuardError):
        prepare()
    with pytest.raises(guard.GuardError):
        guard.confirm("anything")
    assert not zerodha["calls"]


def test_power_needs_the_typed_word(zerodha):
    for wrong in ("", "power", "yes"):
        with pytest.raises(guard.GuardError):
            guard.set_power(True, wrong)
    assert not guard.power_on()


def test_ticket_works_exactly_once(zerodha):
    guard.set_power(True, "POWER")
    t = prepare()["ticket"]
    assert not zerodha["calls"]  # preparing sends nothing
    guard.confirm(t)
    with pytest.raises(guard.GuardError):
        guard.confirm(t)
    assert [c[0] for c in zerodha["calls"]] == ["order"]


def test_ticket_expires_and_newer_replaces_older(zerodha, monkeypatch):
    guard.set_power(True, "POWER")
    first = prepare()["ticket"]
    second = prepare()["ticket"]
    with pytest.raises(guard.GuardError):
        guard.confirm(first)
    monkeypatch.setattr(guard.time, "monotonic", lambda: 1e12)
    with pytest.raises(guard.GuardError):
        guard.confirm(second)
    assert not zerodha["calls"]


@pytest.mark.parametrize("bad", [
    {"qty": 0}, {"qty": -1}, {"qty": 1.0}, {"qty": True}, {"qty": 300}, {"stop": None}, {"stop": 101.0}, {"target": None}, {"target": 99.0},
    {"limit": 120.0}, {"limit": None}, {"limit": float("nan")}, {"side": "SHORT"}, {"product": "NRML"}, {"quote": None},
    {"item": {**ITEM, "symbol": "NOPE"}}, {"item": {**ITEM, "kind": "mf"}}, {"side": "SELL"}, {"order_type": "SL"}])
def test_guard_refuses(zerodha, bad):
    guard.set_power(True, "POWER")
    with pytest.raises(guard.GuardError):
        prepare(**bad)


def test_market_order_needs_a_live_price(zerodha, monkeypatch):
    guard.set_power(True, "POWER")
    monkeypatch.setattr(guard.clock, "is_session_time", lambda: True)
    with pytest.raises(guard.GuardError):
        prepare(order_type="MARKET", limit=None, quote=Quote(100.0, 99.0, time.time() - 900))
    assert prepare(order_type="MARKET", limit=None)["ticket"]


def test_limits_stop_buying_but_never_selling(zerodha):
    zerodha["holdings"] = [{"tradingsymbol": "ABC", "sellable": 50, "left": 50}]
    guard.set_power(True, "POWER")
    zerodha["day_pnl"] = -config.get("power_max_daily_loss")
    with pytest.raises(guard.GuardError):
        prepare()
    guard.halt()
    with pytest.raises(guard.GuardError):
        prepare()
    guard.confirm(prepare(side="SELL", qty=50)["ticket"])
    assert zerodha["calls"][-1][1][1] == "SELL"
    with pytest.raises(guard.GuardError):
        prepare(side="SELL", qty=51)


def test_daily_order_count(zerodha):
    config.update({"power_max_daily_orders": 2})
    guard.set_power(True, "POWER")
    for _ in range(2):
        guard.confirm(prepare()["ticket"])
    with pytest.raises(guard.GuardError):
        prepare()


def test_exit_is_placed_once_for_the_filled_quantity(zerodha):
    guard.set_power(True, "POWER")
    guard.confirm(prepare()["ticket"])
    zerodha["orders"] = [{"order_id": "OID1", "status": "OPEN", "filled_quantity": 4, "average_price": 100}]
    assert guard.protect_filled() == []
    zerodha["orders"] = [{"order_id": "OID1", "status": "CANCELLED", "filled_quantity": 4, "average_price": 100}]
    assert "stop loss and target placed" in guard.protect_filled()[0]
    assert guard.protect_filled() == []
    (name, a), = [c for c in zerodha["calls"] if c[0] == "gtt"]
    assert a == ("ABC", 4, 100.0, 95.0, 92.15, 110.0)  # 3% of room to sell in a fast fall


def test_failed_protection_is_shouted(zerodha, monkeypatch):
    guard.set_power(True, "POWER")
    guard.confirm(prepare()["ticket"])
    zerodha["orders"] = [{"order_id": "OID1", "status": "COMPLETE", "filled_quantity": 10, "average_price": 100}]

    def fail(*a):
        raise kite.KiteError("no")
    monkeypatch.setattr(kite, "place_exit_gtt", fail)
    assert "STOP LOSS FAILED" in guard.protect_filled()[0]


def test_unclear_answer_warns_against_repeating(zerodha, monkeypatch):
    guard.set_power(True, "POWER")
    t = prepare()["ticket"]

    def timeout(*a, **k):
        raise kite.KiteError("timeout", unknown=True)
    monkeypatch.setattr(kite, "place_order", timeout)
    with pytest.raises(guard.GuardError, match="MAY have gone through"):
        guard.confirm(t)


def test_halt_keeps_intraday_stop_orders(zerodha):
    base = {"variety": "regular", "status": "TRIGGER PENDING"}
    zerodha["orders"] = [{**base, "order_id": "1", "transaction_type": "SELL", "order_type": "SL"}, {**base, "order_id": "2", "transaction_type": "BUY", "order_type": "LIMIT", "status": "OPEN"}]
    guard.set_power(True, "POWER")
    guard.halt()
    assert [c[1][1] for c in zerodha["calls"] if c[0] == "cancel"] == ["2"]


def test_sign_in_rejects_a_forged_redirect(monkeypatch):
    import socket
    import urllib.error
    import urllib.request
    vault.put("kite_api_key", "k" * 16)
    vault.put("kite_api_secret", "s" * 32)
    used = []
    monkeypatch.setattr(kite, "finish_login", lambda token, plan: used.append(token) or {"user": "me"})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    login.status.update(state="idle", message="")
    url = login.begin(port, "personal")
    state = url.split("state%3D")[1]
    for query, host in (("/kite?request_token=evil&state=wrong", None), (f"/kite?request_token=evil&state={state}", "evil.example")):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{query}", headers={"Host": host} if host else {})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(req, timeout=5)
    assert not used
    assert urllib.request.urlopen(f"http://127.0.0.1:{port}/kite?request_token=good1234&state={state}", timeout=5).status == 200
    assert used == ["good1234"]

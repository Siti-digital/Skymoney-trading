"""Switching between Zerodha Personal, Kite Connect and Upstox."""
import json
import time

import pytest

from skymoney import config, vault
from skymoney.api import Api
from skymoney.broker import guard, kite
from skymoney.data import feeds, indices
from skymoney.net import NetError


@pytest.fixture
def keys(monkeypatch):
    for plan, letter in (("personal", "P"), ("connect", "C")):
        for part in ("api_key", "api_secret", "access_token"):
            vault.put(kite._name(part, plan), letter * 20)
    vault.put("upstox_token", "U" * 30)
    feeds.reset()
    sent = []
    monkeypatch.setattr(kite, "request", lambda method, url, **k: sent.append((url, k["headers"].get("Authorization", ""))) or json.dumps({"data": {}}).encode())
    yield sent
    feeds.reset()


def q(price):
    return lambda items: {i["symbol"]: feeds.Quote(price, price, time.time()) for i in items}


def test_orders_follow_the_switch_and_prices_always_use_connect(keys):
    kite.funds()
    kite.quote(["NSE:INFY"])
    assert [a[6] for _, a in keys] == ["P", "C"]
    keys.clear()
    assert Api(allow_power=False).save_settings({"kite_plan": "connect"})["ok"]
    kite.funds()
    assert keys[-1][1] == f"token {'C' * 20}:{'C' * 20}"


def test_switching_keeps_both_keys_and_sessions(keys):
    api = Api(allow_power=False)
    for plan in ("connect", "personal", "connect"):
        assert api.save_settings({"kite_plan": plan})["ok"]
    assert kite.connected("personal") and kite.connected("connect")


def test_cannot_switch_to_an_app_without_keys(keys):
    kite.forget("connect")
    assert not Api(allow_power=False).save_settings({"kite_plan": "connect"})["ok"]
    assert config.get("kite_plan") == "personal" and kite.connected("personal")


def test_switching_turns_power_off(keys):
    guard.set_power(True, "POWER")
    Api(allow_power=False).save_settings({"kite_plan": "connect"})
    assert not guard.power_on()


def test_removing_the_unused_app_leaves_power_alone(keys):
    guard.set_power(True, "POWER")
    Api(allow_power=False).forget_key("kite_connect")
    on = guard.power_on()
    guard.set_power(False)
    assert on and kite.connected("personal")


def test_an_ended_session_only_affects_its_own_app(keys, monkeypatch):
    def ended(*a, **k):
        raise NetError("no", 403, {"error_type": "TokenException"})
    monkeypatch.setattr(kite, "request", ended)
    with pytest.raises(NetError):
        kite.quote(["NSE:INFY"])
    assert kite.connected("personal") and not kite.connected("connect")


def test_one_upgraded_app_saved_twice_shares_its_session(keys, monkeypatch):
    vault.put("kite_connect_api_key", "P" * 20)
    monkeypatch.setattr(kite, "request", lambda *a, **k: json.dumps({"data": {"access_token": "NEW"}}).encode())
    kite.finish_login("abcd12345678", "connect")
    assert vault.get("kite_access_token") == vault.get("kite_connect_access_token") == "NEW"


def test_upstox_takes_over_when_kite_fails_and_hands_back(keys, monkeypatch):
    config.update({"feed": "kite"})

    def broken(items):
        raise NetError("plan ended")
    monkeypatch.setattr(feeds.FEEDS["kite"], "quotes", broken)
    monkeypatch.setattr(feeds.FEEDS["upstox"], "quotes", q(10))
    assert feeds.quotes([indices.NIFTY])["^NSEI"].price == 10
    assert feeds.active().name == "upstox" and feeds.standby() == "plan ended" and not feeds.last_error
    monkeypatch.setattr(feeds.FEEDS["kite"], "quotes", q(20))
    monkeypatch.setattr(feeds, "_kite_down", (time.time() - 1, "plan ended"))
    assert feeds.quotes([indices.NIFTY], -1)["^NSEI"].price == 20 and feeds.standby() == ""


def test_not_signed_in_uses_upstox_but_never_delayed_prices(keys):
    config.update({"feed": "kite"})
    vault.drop("kite_connect_access_token")
    assert feeds.active().name == "upstox" and "signed in" in feeds.standby()
    vault.drop("upstox_token")
    assert feeds.active().name == "kite" and feeds.active().ready()


def test_saving_an_upstox_token_switches_from_delayed_prices(keys, monkeypatch):
    monkeypatch.setattr(feeds.FEEDS["upstox"], "quotes", q(10))
    assert Api(allow_power=False).save_key("upstox_token", "T" * 40)["ok"] and config.get("feed") == "upstox"


def test_replacing_a_key_ends_its_old_session(keys):
    Api(allow_power=False).save_key("kite_api_key", "Z" * 16)
    assert not kite.connected("personal") and kite.connected("connect")

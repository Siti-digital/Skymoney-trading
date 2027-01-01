"""The edition for a server: TEST money only, an encrypted key file, and a sign-in in front of every page."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from skymoney import brain, config, edition, gate, keyfile, net, server, vault
from skymoney.api import Api
from skymoney.broker import guard, kite

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "a long test password"
HOST = "pc.tail1234.ts.net"


@pytest.fixture(autouse=True)
def locked(monkeypatch):
    monkeypatch.setattr(edition, "TEST_ONLY", True)
    monkeypatch.setattr(gate, "_wrong", 0)
    monkeypatch.setattr(gate, "_wait_until", 0.0)


# ---------- never real money ----------

def test_this_branch_ships_with_the_lock_on():
    out = subprocess.run([sys.executable, "-c", "from skymoney import edition; print(edition.TEST_ONLY)"], cwd=ROOT, capture_output=True, text=True)
    assert out.stdout.strip() == "True"


def test_power_and_zerodha_are_out_of_reach(monkeypatch):
    monkeypatch.setattr(kite, "connected", lambda *a: True)
    with pytest.raises(guard.GuardError, match="TEST money only"):
        guard.set_power(True, "POWER")
    assert not guard.power_on()
    monkeypatch.setattr(kite, "request", lambda *a, **k: pytest.fail("a request left for Zerodha"))
    for work in (kite.funds, kite.holdings, kite.orders, lambda: kite.place_order("ABC", "BUY", 1, "LIMIT", "CNC", 100.0), lambda: kite.finish_login("x")):
        with pytest.raises(kite.KiteError):
            work()


@pytest.mark.parametrize("host", sorted(edition.CLOSED_HOSTS))
def test_the_network_refuses_zerodha_and_the_ai_companies(host):
    with pytest.raises(net.NetError):
        net.request("GET", f"https://{host}/x")


def test_only_the_upstox_token_can_be_kept():
    for name in vault.NAMES - edition.KEYS:
        with pytest.raises(ValueError, match="no other key"):
            vault.put(name, "x" * 30)
        vault._memory[name] = "left by the desktop app"
        assert vault.get(name) is None
    vault.put("upstox_token", "t" * 30)
    assert vault.get("upstox_token") == "t" * 30


def test_the_api_says_no_as_well():
    api = Api(allow_power=True, web=True)
    assert not api._allow_power
    for answer in (api.power(True, "POWER"), api.save_key("kite_api_key", "abcdefgh12345678"), api.save_key("claude_api_key", "k" * 40), api.kite_login("personal"), api.automation_real(True),
                   api.automation_set(True, "power"), api.automation_set(True, "both"), api.save_settings({"feed": "kite"}), api.save_settings({"ai_provider": "claude"}), api.save_settings({"auto_mode": "both"})):
        assert not answer["ok"]
    assert api.automation_set(True, "test")["ok"] and config.get("auto_mode") == "test"
    assert api.open_link("nse", "ABC")["data"].startswith("https://www.nseindia.com/")
    with pytest.raises(brain.BrainError):
        brain.start_ollama()


# ---------- the encrypted file ----------

@pytest.fixture
def sealed(tmp_path, monkeypatch):
    (tmp_path / "cred").mkdir()
    (tmp_path / "cred" / keyfile.NAME).write_bytes(os.urandom(32))
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path / "cred"))
    return tmp_path


def test_the_token_is_encrypted_and_comes_back(sealed, monkeypatch):
    pytest.importorskip("cryptography")
    ring = keyfile.ring()
    monkeypatch.setattr(vault, "_backend", keyfile.ring)
    vault.put("upstox_token", "secret-token-123456789")
    text = (sealed / "keys.sealed").read_text()
    assert "secret-token" not in text and vault.persistent()
    vault._memory.clear()  # as after a restart
    assert vault.get("upstox_token") == "secret-token-123456789"
    ring.set_password("Skymoney", "upstox_token", "secret-token-123456789")
    assert (sealed / "keys.sealed").read_text() != text  # never the same twice
    assert vault.drop("upstox_token") and ring.get_password("Skymoney", "upstox_token") is None


def test_another_computers_key_opens_nothing(sealed, monkeypatch):
    pytest.importorskip("cryptography")
    keyfile.ring().set_password("Skymoney", "upstox_token", "secret")
    (sealed / "cred" / keyfile.NAME).write_bytes(os.urandom(32))
    monkeypatch.setattr(vault, "_backend", keyfile.ring)
    assert vault.get("upstox_token") is None


def test_without_the_key_there_is_no_file(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert keyfile.ring() is None


# ---------- the door ----------

def test_the_account_needs_the_code_and_a_good_password():
    code = gate.new_code()
    assert not gate.claimed()
    for c, u, p, why in (("AAAA-AAAA-AAAA-AAAA", "owner", PASSWORD, "code"), (code, "x", PASSWORD, "username"), (code, "owner", "short", "12 characters"), (code, "a.long.username", "A.Long.Username", "must not be"), (None, None, None, "code")):
        with pytest.raises(gate.GateError, match=why):
            gate.setup(c, u, p)
    token = gate.setup(code.lower().replace("-", " "), "owner", PASSWORD)
    assert gate.who(token) == "owner" and gate.claimed()
    text = gate._path().read_text()
    assert PASSWORD not in text and token not in text and code not in text
    with pytest.raises(gate.GateError, match="already"):
        gate.setup(code, "thief", PASSWORD)


def test_sign_in_sign_out_and_a_new_password():
    gate.setup(gate.new_code(), "Owner", PASSWORD)
    a, b = gate.login("owner", PASSWORD), gate.login("OWNER ", PASSWORD)
    for u, p in (("owner", "wrong wrong wrong"), ("other", PASSWORD)):
        with pytest.raises(gate.GateError, match="username or password"):
            gate.login(u, p)
    gate.leave(a)
    assert gate.who(a) is None and gate.who(b)
    new = gate.change(b, PASSWORD, "another long password")
    assert gate.who(b) is None and gate.who(new)
    with pytest.raises(gate.GateError):
        gate.login("owner", PASSWORD)
    gate.leave(new, everywhere=True)
    assert gate.who(new) is None


def test_sessions_end(monkeypatch):
    token, now = gate.setup(gate.new_code(), "owner", PASSWORD), time.time()
    monkeypatch.setattr(gate.time, "time", lambda: now + gate.IDLE - 60)
    assert gate.who(token)  # the visit counts
    monkeypatch.setattr(gate.time, "time", lambda: now + 2 * gate.IDLE - 120)
    assert gate.who(token)
    monkeypatch.setattr(gate.time, "time", lambda: now + 3 * gate.IDLE)
    assert gate.who(token) is None
    for junk in (None, "", "x", "x" * 5000):
        assert gate.who(junk) is None


def test_guessing_gets_slower():
    gate.setup(gate.new_code(), "owner", PASSWORD)
    for _ in range(gate.FREE):
        with pytest.raises(gate.GateError, match="not right"):
            gate.login("owner", "wrong wrong wrong")
    with pytest.raises(gate.GateError, match="Wait"):
        gate.login("owner", PASSWORD)  # the right one waits too


# ---------- over the network ----------

@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("SKYMONEY_HOST", HOST)
    api = Api(allow_power=False, web=True)
    monkeypatch.setattr(api, "_soon", lambda *a, **k: None)
    s = server.Server(("127.0.0.1", 0), server.handler(api))
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def go(method, path, body=None, cookie=None, page=None, **head):
        c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=20)
        h = {"Host": HOST, **({"Origin": f"https://{HOST}", "Content-Type": "application/json"} if method == "POST" else {}), **({"Cookie": f"{server.COOKIE}={cookie}"} if cookie else {}), **({"X-Page": page} if page else {}), **{k.replace("_", "-"): v for k, v in head.items()}}
        c.request(method, path, body if isinstance(body, (bytes, str)) else json.dumps(body) if body is not None else None, {k: v for k, v in h.items() if v is not None})
        r = c.getresponse()
        r.text = r.read().decode("utf-8", "replace")
        c.close()
        return r
    yield go
    s.shutdown()
    s.server_close()


def signed_in(web):
    r = web("POST", "/setup", {"code": gate.new_code(), "user": "owner", "password": PASSWORD})
    cookie = r.headers["Set-Cookie"]
    assert all(x in cookie for x in ("__Host-", "Secure", "HttpOnly", "SameSite=Strict", "Path=/"))
    token = cookie.split("=", 1)[1].split(";")[0]
    return token, gate.guard(token)


def test_nothing_is_shown_before_signing_in(web):
    assert 'data-new="yes"' in web("GET", "/").text
    token, page = signed_in(web)
    out = web("GET", "/")
    assert 'data-new="no"' in out.text and "pywebview" not in out.text and out.headers["Cache-Control"] == "no-store"
    assert web("POST", "/call", ["boot", []]).status == 401
    assert web("POST", "/call", ["boot", []], cookie="guess", page=page).status == 401
    inside = web("GET", "/", cookie=token)
    assert "pywebview" in inside.text and page in inside.text and token not in inside.text
    r = json.loads(web("POST", "/call", ["boot", []], cookie=token, page=page).text)
    assert r["ok"] and r["data"]["test_only"] and r["data"]["web"] and not r["data"]["power_allowed"]


def test_other_websites_cannot_use_your_session(web):
    token, page = signed_in(web)
    ask = lambda **k: web("POST", "/call", ["boot", []], **{"cookie": token, "page": page, **k}).status  # noqa: E731
    assert ask() == 200
    assert ask(Origin="https://evil.example") == 403 and ask(Origin=None) == 403 and ask(Origin="null") == 403
    assert ask(page=None) == 403 and ask(page="x" * 64) == 403
    assert ask(Host="evil.example") == 403 and web("GET", "/", cookie=token, Host="evil.example").status == 421
    assert ask(Content_Type="text/plain") == 400
    assert web("GET", "/", cookie=token, Tailscale_Funnel_Request="?1").status == 421  # opened to the internet by mistake


def test_opened_on_the_server_itself(web):
    """Without https a browser refuses the strict cookie, so there is another one. Neither works in the place of the other."""
    here = f"localhost:{server.PORT}"
    made = web("POST", "/setup", {"code": gate.new_code(), "user": "owner", "password": PASSWORD}, Host=here, Origin=f"http://{here}").headers["Set-Cookie"]
    assert made.startswith(server.LOCAL + "=") and "Secure" not in made and "HttpOnly" in made and "SameSite=Strict" in made
    token = made.split("=", 1)[1].split(";")[0]
    assert "pywebview" in web("GET", "/", Host=here, Cookie=f"{server.LOCAL}={token}").text
    assert "pywebview" not in web("GET", "/", Host=here, Cookie=f"{server.COOKIE}={token}").text
    assert "pywebview" not in web("GET", "/", Cookie=f"{server.LOCAL}={token}").text


def test_private_and_desktop_methods_are_closed(web):
    token, page = signed_in(web)
    for name in (*server.CLOSED, "_start", "_close", "__init__", "nothing", 5):
        assert web("POST", "/call", [name, []], cookie=token, page=page).status == 404
    for body in ({}, [], ["boot"], ["boot", {}], "x", "[1"):
        assert web("POST", "/call", body, cookie=token, page=page).status in (400, 404)
    assert web("POST", "/call", "x" * (server.MOST + 1), cookie=token, page=page).status == 400
    for path in ("/../gate.json", "/gate.json", "/skymoney.db", "/call"):
        assert web("GET", path, cookie=token).status == 404


def test_closed_names_are_real_methods():
    assert all(hasattr(Api, name) for name in server.CLOSED)


def test_an_odd_cookie_of_another_program_does_no_harm(web):
    token, _ = signed_in(web)
    for other in ('g_state={"i_l":0,"i_t":[1,2]}', "x=a b", "=", "lonely"):
        assert "pywebview" in web("GET", "/", Cookie=f"{other}; {server.COOKIE}={token}").text


def test_signing_out(web):
    token, page = signed_in(web)
    assert "Max-Age=0" in web("POST", "/logout", {}, cookie=token, page=page).headers["Set-Cookie"]
    assert web("POST", "/call", ["boot", []], cookie=token, page=page).status == 401


def test_it_will_not_start_in_an_edition_with_real_money(monkeypatch, capsys):
    monkeypatch.setattr(edition, "TEST_ONLY", False)
    assert server.main() == 1 and "TEST edition" in capsys.readouterr().out


def test_strange_server_names_are_ignored(monkeypatch):
    monkeypatch.setenv("SKYMONEY_HOST", "evil host/x")
    assert len(server.places()) == 2

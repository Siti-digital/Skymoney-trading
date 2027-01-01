"""The door of the web server: one account, its password, and who is signed in.

The password is kept only as a slow scrypt hash. The account is created in the
browser with a code that the installer shows once, so that nobody else on the
network can claim a new server first."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time

from .keyfile import write_private
from .paths import data_dir

log = logging.getLogger("skymoney")
USER = re.compile(r"^[A-Za-z0-9_.@-]{3,64}$")
LEAST, MOST = 12, 200  # characters of a password
IDLE, LIFE = 7 * 86400, 30 * 86400  # signed out after a week without a visit, and after a month in any case
FREE, LONGEST = 5, 900  # wrong tries before waiting begins, and the longest wait in seconds
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # nothing that looks like something else
_lock = threading.RLock()
_wrong, _wait_until = 0, 0.0


class GateError(ValueError):
    pass


def _path():
    return data_dir() / "gate.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text("utf-8"))
    except FileNotFoundError:
        return {}


def _save(state: dict) -> None:
    write_private(_path(), json.dumps(state))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _slow(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**16, r=8, p=2, maxmem=2**27, dklen=32).hex()


def _patience() -> None:
    left = _wait_until - time.monotonic()
    if left > 0:
        raise GateError(f"Too many wrong tries. Wait {max(1, round(left))} seconds")


def _count(right: bool) -> None:
    global _wrong, _wait_until
    _wrong = 0 if right else _wrong + 1
    if _wrong >= FREE:
        _wait_until = time.monotonic() + min(LONGEST, 15 * 2 ** (_wrong - FREE))
        log.warning("Sign-in: %d wrong tries in a row", _wrong)


def claimed() -> bool:
    with _lock:
        return "user" in _load()


def new_code() -> str:
    """A fresh one-time code. Any account there is must be set up again, and everybody is signed
    out. Trades, settings and the Upstox token stay."""
    code = "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))
    with _lock:
        _save({"code": _digest(code.replace("-", ""))})
    return code


def _password(text) -> str:
    if not isinstance(text, str) or not LEAST <= len(text) <= MOST:
        raise GateError(f"Use a password of at least {LEAST} characters")
    return text


def setup(code, user, password) -> str:
    """Create the account. Returns a signed-in session."""
    with _lock:
        state = _load()
        if "code" not in state:
            raise GateError("This Skymoney already has an account")
        _patience()
        right = hmac.compare_digest(_digest(re.sub(r"[^A-Z0-9]", "", str(code)[:60].upper())), state["code"])
        _count(right)
        if not right:
            raise GateError("That setup code is not right. It is shown on the server when you install")
        if not isinstance(user, str) or not USER.match(user.strip()):
            raise GateError("Use 3 to 64 letters, numbers or . _ - @ for the username")
        user, salt = user.strip(), secrets.token_hex(16)
        if _password(password).lower() == user.lower():
            raise GateError("The password must not be the username")
        _save({"user": user, "salt": salt, "hash": _slow(password, salt), "sessions": {}})
        log.info("Account created")
        return _open()


def _open() -> str:
    token, now, state = secrets.token_urlsafe(32), time.time(), _load()
    alive = {k: s for k, s in state["sessions"].items() if _fresh(s, now)}
    newest = sorted(alive.items(), key=lambda x: x[1]["seen"])[-19:]  # at most 20 browsers at once
    _save(state | {"sessions": dict(newest) | {_digest(token): {"made": now, "seen": now}}})
    return token


def _fresh(s: dict, now: float) -> bool:
    return now - s["seen"] < IDLE and now - s["made"] < LIFE


def _right(state: dict, user, password) -> bool:
    """Takes as long for an unknown name as for a wrong password."""
    given = _slow(str(password)[:MOST], state["salt"])
    return hmac.compare_digest(given, state["hash"]) & hmac.compare_digest(str(user)[:64].strip().lower().encode(), state["user"].lower().encode())


def login(user, password) -> str:
    with _lock:
        state = _load()
        if "user" not in state:
            raise GateError("Create the account first")
        _patience()
        right = _right(state, user, password)
        _count(right)
        if not right:
            raise GateError("The username or password is not right")
        return _open()


def who(token: str | None) -> str | None:
    """The user a session belongs to."""
    if not token or len(token) > 100:
        return None
    with _lock:
        state, now, key = _load(), time.time(), _digest(token)
        s = state.get("sessions", {}).get(key)
        if not s or not _fresh(s, now):
            return None
        if now - s["seen"] > 3600:  # writing this down once an hour is enough
            s["seen"] = now
            _save(state)
        return state["user"]


def guard(token: str) -> str:
    """The word a page must send with every request. Only a page this server made knows it."""
    return hmac.new(token.encode(), b"page", hashlib.sha256).hexdigest()


def leave(token: str, everywhere: bool = False) -> None:
    with _lock:
        state = _load()
        if "sessions" in state:
            _save(state | {"sessions": {} if everywhere else {k: s for k, s in state["sessions"].items() if k != _digest(token)}})


def change(token: str, old, new) -> str:
    """A new password signs out every browser. Returns a new session for this one."""
    with _lock:
        state = _load()
        if not who(token):
            raise GateError("Sign in again")
        _patience()
        right = _right(state, state["user"], old)
        _count(right)
        if not right:
            raise GateError("The current password is not right")
        if _password(new).lower() == state["user"].lower():
            raise GateError("The password must not be the username")
        salt = secrets.token_hex(16)
        _save({"user": state["user"], "salt": salt, "hash": _slow(new, salt), "sessions": {}})
        return _open()

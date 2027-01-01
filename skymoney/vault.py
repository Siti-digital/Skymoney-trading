"""API keys live in the operating system's encrypted store, never in a file.

Windows uses Credential Manager, Linux uses Secret Service (GNOME Keyring or
KWallet). A server without a desktop uses an encrypted file (keyfile.py). If none
of them exists, keys stay in memory for this run only.
"""

from __future__ import annotations

import logging
import threading

from . import edition, keyfile

SERVICE = "Skymoney"
NAMES = frozenset({"upstox_token", "kite_api_key", "kite_api_secret", "kite_access_token",
                   "kite_connect_api_key", "kite_connect_api_secret", "kite_connect_access_token",
                   "claude_api_key", "gpt_api_key", "gemini_api_key", "grok_api_key", "deepseek_api_key", "openrouter_api_key"})

log = logging.getLogger("skymoney")
_memory: dict[str, str] = {}
_lock = threading.Lock()


def _known(name: str) -> None:
    if name not in NAMES:
        raise KeyError(name)


def _shut(name: str) -> bool:
    """Keys this edition must not hold, not even by reading one that the desktop app saved."""
    return edition.TEST_ONLY and name not in edition.KEYS


def _backend():
    try:
        if sealed := keyfile.ring():
            return sealed
        import keyring
        from keyring.backends import fail
        ring = keyring.get_keyring()
        if isinstance(ring, fail.Keyring) or "plaintext" in type(ring).__module__.lower():
            return None
        return ring
    except Exception:
        return None


def persistent() -> bool:
    return _backend() is not None


def put(name: str, value: str) -> None:
    _known(name)
    if _shut(name):
        raise ValueError(f"{edition.WHY}, so it keeps no other key than the Upstox token")
    with _lock:
        _memory[name] = value
        ring = _backend()
        if ring:
            try:
                ring.set_password(SERVICE, name, value)
            except Exception:  # nosec B110 - still usable for this run
                log.warning("The password store did not save %s", name)


def get(name: str) -> str | None:
    _known(name)
    if _shut(name):
        return None
    with _lock:
        if name in _memory:
            return _memory[name] or None
        ring = _backend()
        value = None
        if ring:
            try:
                value = ring.get_password(SERVICE, name)
            except Exception:
                value = None
        _memory[name] = value or ""
        return value


def drop(name: str) -> bool:
    """Forget a key. False means the password store may still hold it."""
    _known(name)
    if _shut(name):
        return True
    with _lock:
        _memory[name] = ""
        ring = _backend()
        if not ring:
            return True
        try:
            if ring.get_password(SERVICE, name) is not None:
                ring.delete_password(SERVICE, name)
            return ring.get_password(SERVICE, name) is None
        except Exception:
            return False

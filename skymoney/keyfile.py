"""Keys in one encrypted file, for a server that has no desktop password store.

Each value is sealed with AES-256-GCM. The key that opens the file is not beside it:
systemd keeps it encrypted under /etc/skymoney, tied to this computer, and hands it
to the running service only (see packaging/server_header.sh). So a copy of the data
folder, a backup for example, does not reveal the keys."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from .paths import data_dir

NAME = "skymoney-key"


def write_private(path: Path, text: str) -> None:
    """Replace a file in one step, readable by this user only."""
    part = path.with_suffix(".part")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, path)


def _master() -> bytes | None:
    folder = os.environ.get("CREDENTIALS_DIRECTORY")
    try:
        key = (Path(folder) / NAME).read_bytes() if folder else b""
    except OSError:
        return None
    return key if len(key) == 32 else None


class KeyFile:
    """Speaks the three words vault.py knows from the desktop password stores."""

    def __init__(self, master: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._box = AESGCM(master)

    @property
    def _path(self) -> Path:
        return data_dir() / "keys.sealed"

    def _read(self) -> dict[str, str]:
        try:
            return json.loads(self._path.read_text("utf-8"))
        except FileNotFoundError:
            return {}

    def get_password(self, service: str, name: str) -> str | None:
        sealed = self._read().get(name)
        if sealed is None:
            return None
        raw = base64.b64decode(sealed)
        return self._box.decrypt(raw[:12], raw[12:], f"{service}/{name}".encode()).decode()

    def set_password(self, service: str, name: str, value: str) -> None:
        nonce = os.urandom(12)
        sealed = nonce + self._box.encrypt(nonce, value.encode(), f"{service}/{name}".encode())
        write_private(self._path, json.dumps(self._read() | {name: base64.b64encode(sealed).decode()}))

    def delete_password(self, service: str, name: str) -> None:
        write_private(self._path, json.dumps({k: v for k, v in self._read().items() if k != name}))


def ring() -> KeyFile | None:
    """The encrypted file, if systemd gave this service the key to it."""
    key = _master()
    return KeyFile(key) if key else None

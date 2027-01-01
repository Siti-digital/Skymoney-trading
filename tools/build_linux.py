"""Packs Skymoney into one file for Linux: dist/Skymoney-linux.sh

Run:  python tools/build_linux.py"""

import base64
import gzip
import hashlib
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".js", ".css", ".html", ".lock"}


def payload(instead: dict[str, bytes] | None = None) -> bytes:
    """`instead`: other contents for some of the files, by their name in the package."""
    files = [p for p in sorted((ROOT / "skymoney").rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    names = [(p, p.relative_to(ROOT).as_posix()) for p in files]
    names += [(ROOT / "packaging" / "requirements.lock", "requirements.lock"), (ROOT / "packaging" / "skymoney.png", "skymoney.png")]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for path, name in names:
            data = (instead or {}).get(name) or path.read_bytes()
            if path.suffix in TEXT:  # anything else must stay as it is, byte for byte
                data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), 9, mtime=0)


def main() -> None:
    body = payload()
    lock = hashlib.sha256((ROOT / "packaging" / "requirements.lock").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    head = (ROOT / "packaging" / "linux_header.sh").read_text("utf-8").replace("\r\n", "\n")
    head = head.replace("@PAYLOAD_SHA@", hashlib.sha256(body).hexdigest()).replace("@LOCK_ID@", lock[:12])
    out = ROOT / "dist" / "Skymoney-linux.sh"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(head.encode() + base64.encodebytes(body))
    print(out, f"{out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()

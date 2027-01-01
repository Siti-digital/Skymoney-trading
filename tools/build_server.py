"""Packs the web server into one file for Ubuntu: dist/Skymoney-server.sh

Run:  python tools/build_server.py"""

import base64
import hashlib
import re

from build_linux import ROOT, payload

# What only a window on a desktop needs. Everything else comes from the same checked list.
DESKTOP = re.compile(r"^(bottle|clr-loader|jaraco-|jeepney|keyring|more-itertools|backports-tarfile|importlib-metadata|lazy-importer|zipp|packaging|proxy-tools|pyobjc|pyqt6|pythonnet|pywebview|pywin32|qtpy|secretstorage)")


def lock() -> bytes:
    text = (ROOT / "packaging" / "requirements.lock").read_text("utf-8").replace("\r\n", "\n")
    parts = re.split(r"(?m)^(?=[A-Za-z0-9])", text)
    return "".join(p for p in parts if not DESKTOP.match(p.lower())).encode()


def main() -> None:
    packages = lock()
    body = payload({"requirements.lock": packages})
    head = (ROOT / "packaging" / "server_header.sh").read_text("utf-8").replace("\r\n", "\n")
    head = head.replace("@PAYLOAD_SHA@", hashlib.sha256(body).hexdigest()).replace("@LOCK_ID@", hashlib.sha256(packages).hexdigest()[:12])
    out = ROOT / "dist" / "Skymoney-server.sh"
    out.write_bytes(head.encode() + base64.encodebytes(body))
    print(out.name, f"{out.stat().st_size / 1024:.0f} KB,", len(re.findall(rb"(?m)^[A-Za-z0-9]", packages)), "packages")


if __name__ == "__main__":
    main()

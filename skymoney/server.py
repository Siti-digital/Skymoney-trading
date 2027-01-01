"""Skymoney in a browser. Runs all day on one computer and is opened from others.

It listens on this computer only. Tailscale brings in your own devices, encrypted,
and nothing is open to the internet. Behind that there is still a sign-in, and every
request must come from a page this server made.

    python -m skymoney.server             start it (systemd does this)
    python -m skymoney.server --new-code  a new setup code, and everybody signed out"""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import app, edition, gate
from .paths import resource

log = logging.getLogger("skymoney")
PORT = int(os.environ.get("SKYMONEY_PORT") or 8770)
NAME = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
COOKIE = "__Host-skymoney"  # browsers take this name over https only, and never from another website
LOCAL = "skymoney-local"  # on the server itself, which is opened without https
MOST = 100_000  # bytes in one request
# What only makes sense on a desktop, or with real money
CLOSED = frozenset({"power", "halt", "prepare_order", "prepare_exits", "confirm_order", "cancel_live", "dismiss_alarm", "kite_login",
                    "automation_real", "cloud_models", "start_with_windows"})
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
           "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}
SHIM = """<script nonce="{{nonce}}">window.pywebview={api:new Proxy({},{get:(_,m)=>async(...a)=>{const r=await fetch("/call",
{method:"POST",headers:{"Content-Type":"application/json","X-Page":"%s"},body:JSON.stringify([m,a])});if(r.status===401){location.reload();return new Promise(()=>{})}return r.json()}})};
window.door=async(path,body)=>{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-Page":"%s"},body:JSON.stringify(body||{})});
const d=await r.json();if(!d.ok)throw new Error(d.error);location.reload()};</script>"""


def places() -> dict[str, str]:
    """Each name this server answers to, with the origin its own pages have."""
    out = {f"{h}:{PORT}": f"http://{h}:{PORT}" for h in ("localhost", "127.0.0.1")}
    name = os.environ.get("SKYMONEY_HOST", "").strip().lower().rstrip(".")
    return out | ({name: f"https://{name}"} if NAME.match(name) else {})


def door(new: bool) -> str:
    """The sign-in page, or the one that creates the account."""
    import secrets
    nonce, read = secrets.token_urlsafe(18), lambda name: resource("ui", name).read_text("utf-8")
    policy = f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; form-action 'none'"
    return read("door.html").replace("{{policy}}", policy).replace("{{style}}", read("app.css")).replace("{{script}}", read("door.js")).replace("{{nonce}}", nonce).replace("{{new}}", "yes" if new else "no")


def handler(api):
    methods = {m for m in dir(api) if not m.startswith("_") and callable(getattr(api, m))} - CLOSED

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "Skymoney", ""
        timeout = 75
        _unread = 0

        def _send(self, body: bytes, kind: str = "text/plain", code: int = 200, cookie: str = "") -> None:
            small = len(body) > 1200 and "gzip" in self.headers.get("Accept-Encoding", "")
            body = gzip.compress(body, 5) if small else body
            self.send_response(code)
            for k, v in HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")  # the rest stands in the page itself
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            if small:
                self.send_header("Content-Encoding", "gzip")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, out, code: int = 200, cookie: str = "") -> None:
            self._send(json.dumps(out).encode(), "application/json", code, cookie)

        def _refuse(self, code: int, text: str = "") -> None:
            if 0 < self._unread <= 10 * MOST:  # hanging up on someone who is still talking can lose the answer
                self.rfile.read(self._unread)
            self.close_connection = True
            self._json({"ok": False, "error": text or "Not allowed"}, code)

        def _home(self) -> str | None:
            """The origin this request belongs to. None: another website, or the open internet."""
            if self.headers.get("Tailscale-Funnel-Request") is not None:
                return None
            return places().get(self.headers.get("Host", "").lower())

        def _token(self) -> str | None:
            """Read by hand: Python's own reader gives up on all cookies when another site on this name left an odd one."""
            pairs = (c.strip().partition("=") for c in self.headers.get("Cookie", "").split(";"))
            return next((value for name, _, value in pairs if name == self._cookie()), None)

        def _cookie(self) -> str:
            return COOKIE if (self._home() or "").startswith("https:") else LOCAL

        def _session(self, token: str) -> str:
            name = self._cookie()
            return f"{name}={token}; Path=/; {'Secure; ' if name == COOKIE else ''}HttpOnly; SameSite=Strict; Max-Age={gate.LIFE if token else 0}"

        def do_GET(self) -> None:
            if not self._home():
                return self._refuse(421, "Open Skymoney at its own address")
            if self.path == "/health":
                return self._send(b"ok")
            if self.path != "/":
                return self._send(b"", code=404)
            token = self._token()
            if gate.who(token):
                word = gate.guard(token)
                return self._send(app.page(SHIM % (word, word), "'self'").encode(), "text/html; charset=utf-8")
            self._send(door(not gate.claimed()).encode(), "text/html; charset=utf-8")

        do_HEAD = do_GET

        def do_POST(self) -> None:
            home, size = self._home(), self.headers.get("Content-Length", "")
            self._unread = int(size) if size.isascii() and size.isdigit() and len(size) < 12 else -1
            if not home or self.headers.get("Origin") != home:
                return self._refuse(403)
            if self.headers.get("Transfer-Encoding") or not 0 <= self._unread <= MOST or self.headers.get_content_type() != "application/json":
                return self._refuse(400)
            try:
                raw, self._unread = self.rfile.read(self._unread), 0
                body = json.loads(raw)
            except ValueError:
                return self._refuse(400)
            try:
                if self.path in ("/setup", "/login"):
                    if not isinstance(body, dict):
                        return self._refuse(400)
                    token = gate.setup(body.get("code"), body.get("user"), body.get("password")) if self.path == "/setup" else gate.login(body.get("user"), body.get("password"))
                    return self._json({"ok": True}, cookie=self._session(token))
                token = self._token()
                if not gate.who(token):
                    return self._json({"ok": False, "error": "Sign in again"}, 401)
                if self.headers.get("X-Page", "") != gate.guard(token):
                    return self._refuse(403)
                if self.path == "/logout" and isinstance(body, dict):
                    gate.leave(token, body.get("everywhere") is True)
                    return self._json({"ok": True}, cookie=self._session(""))
                if self.path == "/password" and isinstance(body, dict):
                    return self._json({"ok": True}, cookie=self._session(gate.change(token, body.get("old"), body.get("new"))))
            except gate.GateError as exc:
                return self._json({"ok": False, "error": str(exc)})
            if self.path != "/call" or not isinstance(body, list) or len(body) != 2 or not isinstance(body[1], list) or body[0] not in methods:
                return self._json({"ok": False, "error": edition.WHY if isinstance(body, list) and body and body[0] in CLOSED else "Not found"}, 404)
            self._json(getattr(api, body[0])(*body[1]))

        def log_message(self, *a) -> None:
            pass

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        kind = sys.exc_info()[0]
        if not issubclass(kind, (ConnectionError, TimeoutError)):  # a browser that went away is no fault
            log.warning("Web request: %s", kind.__name__)


def main() -> int:
    if not edition.TEST_ONLY:  # nobody must ever reach real money through a web page
        print("The web server only runs in the TEST edition")
        return 1
    if "--new-code" in sys.argv:
        print(gate.new_code())
        return 0
    app.setup_logging()
    log.addHandler(logging.StreamHandler())
    lock = app.single_instance()
    if lock is None:
        print("Skymoney is already running on this data")
        return 1
    from .api import Api
    api = Api(allow_power=False, web=True)
    server = Server(("127.0.0.1", PORT), handler(api))
    api._start()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    log.info("Skymoney answers at %s", ", ".join(places().values()))
    server.serve_forever()
    api._close()
    return 0


if __name__ == "__main__":
    from . import desktop
    desktop.end(main())

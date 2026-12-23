"""Catches Zerodha's sign-in redirect.

A tiny listener on this computer only (127.0.0.1), alive for at most three
minutes, that accepts one request carrying the random state we just issued.
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from . import kite

PAGE = ("<!doctype html><meta charset=utf-8><title>Skymoney</title><body style='background:#0c0e0d;color:#e6e8e3;font:16px system-ui;padding:15vh 10vw'>"
        "<h1 style='font-weight:500'>{}</h1><p>{}</p>")
status = {"state": "idle", "message": "", "plan": ""}
_lock = threading.Lock()


def begin(port: int, plan: str) -> str:
    state = secrets.token_urlsafe(24)
    url = kite.login_url(state, plan)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            q = parse_qs(parts.query)
            sent = q.get("state", [""])[0]
            host_ok = self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")
            if parts.path != "/kite" or not host_ok or not hmac.compare_digest(sent.encode(), state.encode()):
                self._reply(403, "Not accepted", "This link does not belong to the current sign-in.")
                return
            try:
                user = kite.finish_login(q.get("request_token", [""])[0], plan)["user"]
                status.update(state="done", message=f"Signed in as {user}")
                self._reply(200, "Zerodha is connected", "You can close this tab and go back to Skymoney.")
            except Exception as exc:
                status.update(state="failed", message=str(exc) if isinstance(exc, kite.KiteError) else "Sign-in failed")
                self._reply(400, "Sign-in failed", "Go back to Skymoney and try again.")
            self.server.finished = True

        def _reply(self, code, title, text):
            body = PAGE.format(title, text).encode()
            self.send_response(code)
            for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass  # the request line holds the one-time code

    with _lock:
        if status["state"] == "waiting":
            raise kite.KiteError("A sign-in is already waiting. Finish it in your browser, or try again in 3 minutes")
        try:
            server = HTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            raise kite.KiteError(f"Port {port} is in use. Change it in Settings and in your Kite app's redirect URL") from None
        status.update(state="waiting", plan=plan, message="Waiting for you to sign in at Zerodha")
    server.timeout, server.finished = 1, False

    def serve():
        end = time.monotonic() + 180
        while not server.finished and time.monotonic() < end:
            server.handle_request()
        server.server_close()
        if not server.finished:
            status.update(state="failed", message="Sign-in timed out")
    threading.Thread(target=serve, daemon=True).start()
    return url

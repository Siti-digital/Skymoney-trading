"""Development only: serves the screen to a browser for testing. TEST mode only,
this computer only, and every call needs the token created at start-up.

    python tools/devserver.py 8765
"""

import json
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SKYMONEY_HOME", str(ROOT / ".devdata"))  # never your real account
from skymoney import app  # noqa: E402
from skymoney.api import Api  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
TOKEN = secrets.token_urlsafe(24)
api = Api(allow_power=False)
METHODS = {m for m in dir(api) if not m.startswith("_")}
SHIM = """<script nonce="{{nonce}}">window.pywebview={api:new Proxy({},{get:(_,m)=>(...a)=>fetch('/call',{method:'POST',
headers:{'X-Token':'%s'},body:JSON.stringify([m,a])}).then(r=>r.json())})};</script>""" % TOKEN


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, kind: str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if self.path != "/" or not self._host_ok():
            return self._send(b"", "text/plain", 404)
        self._send(app.page(SHIM, "'self'").encode(), "text/html; charset=utf-8")

    def do_POST(self):
        if not self._host_ok() or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self._send(b"", "text/plain", 403)
        method, args = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 100_000)))
        if method not in METHODS:
            return self._send(b"", "text/plain", 404)
        self._send(json.dumps(getattr(api, method)(*args)).encode(), "application/json")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    app.setup_logging()
    api._start()
    print(f"http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

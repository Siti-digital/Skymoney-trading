"""The only door to the internet for Skymoney's own requests.

HTTPS only, certificate checks always on, a fixed host list, a size cap, and
redirects followed by hand so that a redirect can never leave the host list.
"""

from __future__ import annotations

import json
import threading
import time
from urllib.parse import urljoin, urlsplit

import requests

ALLOWED_HOSTS = frozenset({
    "niftyindices.com", "www.niftyindices.com",
    "nsearchives.nseindia.com",
    "portal.amfiindia.com", "www.amfiindia.com",
    "api.mfapi.in",
    "api.upstox.com", "assets.upstox.com",
    "api.kite.trade",
    # Free headline feeds
    "economictimes.indiatimes.com", "www.livemint.com", "www.business-standard.com", "www.thehindubusinessline.com",
    # AI companies, reached only after you save a key for one
    "api.anthropic.com", "api.openai.com", "generativelanguage.googleapis.com", "api.grok.com", "api.deepseek.com", "openrouter.ai",
})
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
SECRET = ("authorization", "x-api-key", "x-goog-api-key")
MAX_BYTES = 40 * 1024 * 1024


class NetError(Exception):
    def __init__(self, message: str, status: int = 0, body: dict | None = None):
        super().__init__(message)
        self.status = status
        self.body = body or {}


_local = threading.local()


def _session() -> requests.Session:
    if not hasattr(_local, "session"):
        s = requests.Session()
        s.trust_env = False  # ignore proxies and .netrc from the environment
        s.headers["User-Agent"] = AGENT
        _local.session = s
    return _local.session


def _check(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or parts.port not in (None, 443):
        raise NetError(f"Blocked request to {parts.hostname or 'an unknown host'}")
    return parts.hostname


def request(method: str, url: str, *, params=None, data=None, headers=None,
            timeout: float = 25, retries: int = 2) -> bytes:
    """Return the body. Only GETs are retried: repeating an order would be unsafe."""
    host = _check(url)
    attempts = retries + 1 if method == "GET" else 1
    for attempt in range(attempts):
        try:
            target, hops = url, 0
            while True:
                resp = _session().request(method, target, params=params if hops == 0 else None, data=data,
                                          headers=headers, timeout=(8, timeout), allow_redirects=False, stream=True)
                if resp.is_redirect and method == "GET" and hops < 3:
                    target = urljoin(target, resp.headers["Location"])
                    resp.close()
                    # Credentials must never follow a redirect to another host.
                    if _check(target) != host and any(k.lower() in SECRET for k in headers or ()):
                        raise NetError("Blocked a redirect that would leak credentials")
                    hops += 1
                    continue
                break
            chunks, size = [], 0
            for chunk in resp.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise NetError(f"{host} sent too much data")
                chunks.append(chunk)
            body = b"".join(chunks)
            if resp.status_code >= 500 and attempt + 1 < attempts:
                time.sleep(0.6 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                parsed = {}
                try:
                    parsed = json.loads(body)
                except ValueError:
                    pass
                raise NetError(f"{host} answered {resp.status_code}", resp.status_code,
                               parsed if isinstance(parsed, dict) else {})
            return body
        except requests.RequestException as exc:
            if attempt + 1 >= attempts:
                # The exception text can hold the full URL, so report the type only.
                raise NetError(f"Could not reach {host} ({type(exc).__name__})") from None
            time.sleep(0.6 * (attempt + 1))
    raise NetError(f"Could not reach {host}")


def get(url: str, **kw) -> bytes:
    return request("GET", url, **kw)

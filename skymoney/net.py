"""The only door to the internet for Skymoney's own requests.

HTTPS only, certificate checks always on, a fixed host list, a size cap, and
redirects followed by hand so that a redirect can never leave the host list.

A host has several addresses, and on some lines a few of them hang for seconds.
So we try them a moment apart and keep whichever answers first.
"""

from __future__ import annotations

import json
import logging
import selectors
import socket
import ssl
import threading
import time
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError

from . import edition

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
STREAM_HOSTS = frozenset({"wsfeeder-api.upstox.com"})  # live prices, sent to us as they change
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
SECRET = ("authorization", "x-api-key", "x-goog-api-key")
MAX_BYTES = 40 * 1024 * 1024


class NetError(Exception):
    def __init__(self, message: str, status: int = 0, body: dict | None = None):
        super().__init__(message)
        self.status = status
        self.body = body or {}


# ---------- opening a connection ----------

STAGGER = 0.25  # seconds before the next address joins the race
_known: dict[str, tuple[float, list]] = {}  # host: when looked up, and its addresses
_best: dict[str, tuple] = {}  # the address that won last time


def _addresses(host: str, port: int, wait: float) -> list:
    """Looked up in a side thread, because a stuck name lookup cannot be interrupted."""
    at, known = _known.get(host, (0.0, []))
    if known and time.monotonic() - at < 300:
        return known
    box: list = []

    def look():
        try:
            box.append(list(dict.fromkeys((r[0], r[4]) for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))))
            _known[host] = (time.monotonic(), box[0])
        except OSError as exc:
            box.append(exc)
    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(min(wait, 2.0) if known else wait)
    if box and isinstance(box[0], list) and box[0]:
        return box[0]
    if known:
        return known
    raise box[0] if box and isinstance(box[0], socket.gaierror) else socket.gaierror(f"No address for {host}")


def race(host: str, port: int = 443, timeout: float = 8.0) -> socket.socket:
    """The first of the host's addresses to answer. Each is tried twice, as the first knock can get lost."""
    end = time.monotonic() + timeout
    found = _addresses(host, port, timeout)
    kinds = [[a for a in found if a[0] == kind] for kind in dict.fromkeys(a[0] for a in found)]
    mixed = [group[n] for n in range(max(map(len, kinds))) for group in kinds if n < len(group)]
    best = _best.get(host)
    waiting = sorted(mixed, key=lambda a: a != best)[:4] * 2
    fault: OSError = socket.timeout("timed out")
    pending = 0
    with selectors.DefaultSelector() as ring:
        try:
            due = 0.0
            while (now := time.monotonic()) < end and (waiting or pending):
                if waiting and (now >= due or not pending):
                    family, address = at = waiting.pop(0)
                    s = None
                    try:
                        s = socket.socket(family, socket.SOCK_STREAM)
                        s.setblocking(False)
                        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        s.connect_ex(address)
                        ring.register(s, selectors.EVENT_WRITE, at)
                        pending += 1
                    except OSError as exc:  # for example no IPv6 on this line
                        fault = exc
                        if s:
                            s.close()
                    due = now + STAGGER
                    continue
                for key, _ in ring.select(max(0.0, min(end, due if waiting else end) - now)):
                    s = key.fileobj
                    ring.unregister(s)
                    pending -= 1
                    code = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                    if code == 0:
                        try:
                            s.getpeername()
                            _best[host] = key.data
                            s.settimeout(timeout)
                            return s
                        except OSError as exc:
                            fault = exc
                    else:
                        fault = OSError(code, "connection refused or unreachable")
                    s.close()
        finally:
            for key in list(ring.get_map().values()):
                ring.unregister(key.fileobj)
                key.fileobj.close()
    raise fault


class _Connection(HTTPSConnection):
    def _new_conn(self) -> socket.socket:
        try:
            return race(self._dns_host, self.port, self.timeout if isinstance(self.timeout, (int, float)) else 8.0)
        except socket.gaierror as exc:
            raise NameResolutionError(self.host, self, exc) from exc
        except TimeoutError as exc:
            raise ConnectTimeoutError(self, f"Connection to {self.host} timed out") from exc
        except OSError as exc:
            raise NewConnectionError(self, f"Could not connect: {exc}") from exc


class _Pool(HTTPSConnectionPool):
    ConnectionCls = _Connection


class _Adapter(HTTPAdapter):
    def init_poolmanager(self, *a, **kw):
        super().init_poolmanager(*a, **kw)
        self.poolmanager.pool_classes_by_scheme = {"https": _Pool}  # nothing here speaks plain http


# ---------- requests ----------

IDLE = 20.0  # an open connection unused for longer is not trusted again
_spare: dict[str, list] = {}  # host: [(when last used, session)]
_lock = threading.Lock()


def _session(host: str = "", reuse: bool = False) -> requests.Session:
    """A session nobody else is using. Screens ask from a new thread each time, so
    open connections are kept here rather than per thread."""
    while reuse:
        with _lock:
            at, s = _spare[host].pop() if _spare.get(host) else (0.0, None)
        if s is None:
            break
        if time.monotonic() - at < IDLE:
            return s
        s.close()
    s = requests.Session()
    s.trust_env = False  # ignore proxies and .netrc from the environment
    s.headers["User-Agent"] = AGENT
    s.mount("https://", _Adapter())
    return s


def _keep(host: str, s: requests.Session) -> None:
    now = time.monotonic()
    with _lock:
        old = [x for x in _spare.get(host, []) if now - x[0] >= IDLE]
        _spare[host] = [*(x for x in _spare.get(host, []) if now - x[0] < IDLE), (now, s)]
        extra = _spare[host][:-6]
        _spare[host] = _spare[host][-6:]
    for _, x in [*old, *extra]:
        x.close()


def _check(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or edition.TEST_ONLY and parts.hostname in edition.CLOSED_HOSTS or parts.port not in (None, 443):
        raise NetError(f"Blocked request to {parts.hostname or 'an unknown host'}")
    return parts.hostname


def request(method: str, url: str, *, params=None, data=None, headers=None,
            timeout: float = 25, retries: int = 2, connect: float = 8) -> bytes:
    """Return the body. Only GETs are retried: repeating an order would be unsafe.
    For the same reason only GETs reuse a connection, which may have gone dead."""
    host = _check(url)
    attempts = retries + 1 if method == "GET" else 1
    for attempt in range(attempts):
        s, whole = _session(host, method == "GET" and attempt == 0), False
        try:
            target, hops = url, 0
            while True:
                resp = s.request(method, target, params=params if hops == 0 else None, data=data,
                                          headers=headers, timeout=(connect, timeout), allow_redirects=False, stream=True)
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
            body, whole = b"".join(chunks), True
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
        finally:
            if whole and method == "GET":
                _keep(host, s)
            else:
                s.close()
    raise NetError(f"Could not reach {host}")


def get(url: str, **kw) -> bytes:
    return request("GET", url, **kw)


# ---------- a live stream ----------

_quiet = logging.getLogger("skymoney.stream")  # its messages could hold the one-time address
_quiet.addHandler(logging.NullHandler())
_quiet.propagate = False


def stream(url: str, timeout: float = 6.0):
    """An open WebSocket, under the same rules as every other request."""
    import certifi
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect
    parts = urlsplit(url)
    if parts.scheme != "wss" or parts.hostname not in STREAM_HOSTS or parts.port not in (None, 443):
        raise NetError(f"Blocked a stream from {parts.hostname or 'an unknown host'}")
    try:
        s = race(parts.hostname, 443, timeout)
    except OSError as exc:
        raise NetError(f"Could not reach {parts.hostname} ({type(exc).__name__})") from None
    try:
        return connect(url, sock=s, ssl=ssl.create_default_context(cafile=certifi.where()), server_hostname=parts.hostname, compression=None, proxy=None,
                       user_agent_header=None, open_timeout=timeout, close_timeout=1, ping_interval=15, ping_timeout=10, max_size=8 * 1024 * 1024, logger=_quiet)
    except (OSError, WebSocketException) as exc:
        s.close()
        raise NetError(f"{parts.hostname} did not open the stream ({type(exc).__name__})") from None

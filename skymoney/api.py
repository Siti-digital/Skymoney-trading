"""Everything the screen may ask for. Each call checks its input and returns
{"ok": true, "data": ...} or {"ok": false, "error": "..."}; nothing raises."""

from __future__ import annotations

import functools
import logging
import math
import re
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from urllib.parse import quote as urlquote

from . import __version__, brain, clock, config, db, momentum, scanner, vault
from .analysis import plan
from .analysis.strategies import LIBRARY
from .broker import costs, guard, kite, login, paper
from .data import feeds, indices, prices, universe
from .net import NetError

log = logging.getLogger("skymoney")
SYMBOL = re.compile(r"^[A-Z0-9&_-]{1,30}$")
MOST = 10_000
MOST_BACKTEST = 500
FIRST_YEAR = 2008  # the company lists start here
KNOWN = (ValueError, RuntimeError, NetError, brain.BrainError, kite.KiteError, guard.GuardError)
KEY_SHAPES = {
    "upstox_token": re.compile(r"^[A-Za-z0-9_\-.=]{20,4000}$"),
    "kite_api_key": re.compile(r"^[A-Za-z0-9]{8,64}$"),
    "kite_api_secret": re.compile(r"^[A-Za-z0-9]{16,128}$"),
    "kite_connect_api_key": re.compile(r"^[A-Za-z0-9]{8,64}$"),
    "kite_connect_api_secret": re.compile(r"^[A-Za-z0-9]{16,128}$"),
}


def call(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kw):
        try:
            return {"ok": True, "data": _plain(fn(*args, **kw))}
        except KNOWN as exc:
            out = {"ok": False, "error": str(exc) or type(exc).__name__}
            if getattr(exc, "url", ""):
                out["url_kind"] = "cdsl"
                args[0]._cdsl = exc.url
            return out
        except TypeError as exc:
            log.warning("Bad call to %s: %s", fn.__name__, exc)
            return {"ok": False, "error": "That request was not valid"}
        except Exception:
            log.exception("%s failed", fn.__name__)
            return {"ok": False, "error": "Something went wrong. Details are in the log file"}
    return wrapper


def _plain(x):
    """NumPy values and NaN do not survive the trip to JavaScript."""
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if hasattr(x, "item"):
        x = x.item()
    return None if isinstance(x, float) and not math.isfinite(x) else x


def _symbol(x) -> str:
    if not isinstance(x, str) or not SYMBOL.match(x):
        raise ValueError("Unknown symbol")
    return x


def _segment(x) -> str:
    if x not in universe.SEGMENTS:
        raise ValueError("Unknown section")
    return x


def _count(x) -> int:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not 1 <= x <= MOST:
        raise ValueError(f"Choose a number from 10 to {MOST}")
    return max(10, int(x))  # signals compare stocks with each other, so a few alone mean little


def _sector(x) -> str:
    if not isinstance(x, str) or len(x) > 80:
        raise ValueError("Unknown sector")
    return x


def _price(x) -> float | None:
    if x in (None, ""):
        return None
    if isinstance(x, bool):
        raise ValueError("Not a valid price")
    try:
        x = float(x)
    except (TypeError, ValueError):
        raise ValueError("Not a valid price") from None
    if not math.isfinite(x) or not 0 < x < 1e8:
        raise ValueError("Not a valid price")
    return x


def _brief(r: dict) -> dict:
    prev = r.get("prev") or 0
    return {"symbol": r["symbol"], "name": r["name"], "sector": r["sector"], "kind": r["kind"], "price": r["close"], "day": round(100 * (r["close"] / prev - 1), 2) if prev else None,
            "mcap": r.get("mcap", 0), "turnover": r["turnover"], "listed": r.get("listed", ""), "series": r["series"]}


def _market(nifty) -> dict:
    """Open or closed. Holidays show up as a session with no NIFTY trades today;
    delayed prices need until 9:40 to prove it."""
    now, status, holiday = clock.now(), clock.status(), False
    if status == "Open" and nifty and now.hour * 60 + now.minute >= 580 and datetime.fromtimestamp(nifty.ts, clock.IST).date() < now.date():
        status, holiday = "Closed", True
    return {"market": status, "holiday": holiday, "hours": f"{clock.OPEN:%H:%M} to {clock.CLOSE:%H:%M}"}


class Api:
    """pywebview exposes the public methods to our own page. Names starting with
    an underscore stay private."""

    def __init__(self, allow_power: bool = True):
        self._allow_power = allow_power
        self._notices: deque = deque(maxlen=50)
        self._notice_id = 0
        self._directory: dict[str, dict] = {}
        self._directory_day = ""
        self._live: dict = {}
        self._live_at = 0.0
        self._cdsl = ""
        self._book: list[dict] = []
        self._book_key: tuple = ()
        self._lists_at = 0.0
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ---------- internals ----------

    def _notify(self, text: str, tone: str = "info") -> None:
        with self._lock:
            self._notice_id += 1
            self._notices.append({"id": self._notice_id, "text": text, "tone": tone})

    def _lookup(self, symbol: str) -> dict | None:
        """The trusted record for a symbol, always from exchange files."""
        if symbol.startswith("MF"):
            found = next((r for r in universe.members("mf") if r["symbol"] == symbol), None)
            if found:
                return found
        day = universe.latest_bhav()["day"]
        with self._lock:
            if self._directory_day != day:
                book = {}
                caps = universe.listed_equities()
                rows = universe.latest_bhav()["rows"]
                for key, r in rows.items():
                    s, series = key.split("|")
                    if s in caps and series in ("EQ", "BE"):
                        if s not in book or series == "EQ":
                            book[s] = {"symbol": s, "name": caps[s]["name"], "isin": caps[s]["isin"], "sector": "", "kind": "equity", "series": series,
                                       "close": r["close"], "turnover": r["turnover"]}
                for segment in ("etf", "bond"):
                    for r in universe.members(segment):
                        book[r["symbol"]] = r
                self._directory, self._directory_day = book, day
            return self._directory.get(symbol)

    def _search_book(self) -> list[dict]:
        """Everything that can be found by search, best known first."""
        key = (universe.latest_bhav()["day"], config.get("penny_price"), db.refresh_from)
        if self._book_key != key or not self._book:
            book = [{"symbol": n, "name": n, "kind": "index", "segment": "index", "sector": "Index", "price": None, "day": None} for n in indices.names()]
            whole = True
            for segment in ("large", "mid", "small", "etf", "bond", "mf"):
                try:
                    book += [{**_brief(r), "segment": segment} for r in universe.members(segment)]
                except NetError:
                    whole = False  # one source being down must not break search for the rest
            self._book, self._book_key = book, key if whole else ()
        return self._book

    def _item(self, symbol: str) -> dict:
        item = self._lookup(_symbol(symbol))
        if not item:
            raise ValueError("That security is not trading on NSE")
        return item

    def _live_account(self, force=False) -> dict:
        """Zerodha account, refreshed at most every 10 seconds."""
        if force or time.time() - self._live_at > 10:
            data = {"funds": kite.funds(), "holdings": kite.holdings(), "positions": kite.positions()}
            data["total"] = data["funds"]["available"] + sum(h["price"] * h["qty"] for h in data["holdings"]) \
                + sum(p["price"] * p["qty"] for p in data["positions"] if p["qty"] > 0)
            self._live, self._live_at = data, time.time()
        return self._live

    def _owned(self) -> dict[str, dict]:
        out = {}
        if guard.power_on():
            acct = self._live_account()
            for h in [*acct["holdings"], *(p for p in acct["positions"] if p["qty"] > 0)]:
                out[h["symbol"]] = {"qty": h["qty"], "avg": h["avg"] or h["price"], "stop": None, "target": None,
                                    "weight": 100 * h["price"] * h["qty"] / max(acct["total"], 1)}
            for g in kite.gtts():
                s = kite.plain_symbol(g["symbol"])
                if s in out and g["status"] == "active" and g["type"] == "two-leg":
                    out[s]["stop"], out[s]["target"] = g["triggers"][0], g["triggers"][1]
            return out
        acct = paper.summary(self._lookup)
        return {p["symbol"]: {"qty": p["qty"], "avg": p["avg"], "stop": p["stop"], "target": p["target"], "weight": 100 * p["value"] / max(acct["total"], 1)}
                for p in acct["positions"]}

    def _capital(self) -> tuple[float, float]:
        if guard.power_on():
            acct = self._live_account()
            return acct["total"], min(acct["funds"]["available"], config.get("power_max_order"))
        acct = paper.summary(self._lookup)
        return acct["total"], acct["available"]

    def _watch(self) -> None:
        """Background loop: fills TEST orders, watches exits, protects real buys."""
        caught_up, looked = False, None
        while not self._stop.wait(3):
            try:
                if not caught_up:
                    n = paper.catch_up()
                    caught_up = True
                    if n:
                        self._notify(f"{n} TEST position{'s' if n > 1 else ''} hit a stop or target while the app was closed")
                before = db.one("SELECT COALESCE(MAX(done),0) AS t FROM orders")["t"]
                if paper.step(self._lookup):
                    for o in db.rows("SELECT * FROM orders WHERE done>? OR (done=? AND status!='PENDING') ORDER BY id DESC LIMIT 5", (before, before)):
                        if o["status"] == "FILLED":
                            self._notify(f"TEST {o['side'].lower()} filled: {o['qty']:g} {o['symbol']} at ₹{o['fill']:,.2f}" + (f" ({o['note']})" if o["side"] == "SELL" else ""))
                        elif o["status"] == "REJECTED":
                            self._notify(f"TEST order for {o['symbol']} rejected: {o['note']}", "bad")
                if looked != clock.last_close_time():
                    looked = clock.last_close_time()
                    for text in momentum.daily():
                        self._notify(text)
                filled = momentum.step(self._lookup)
                if filled:
                    self._notify(f"Momentum: {filled} TEST order{'s' if filled > 1 else ''} done")
                if kite.connected():
                    for text in guard.protect_filled():
                        self._notify(text, "bad" if "FAILED" in text or "check in Kite" in text or "could not find" in text else "good")
            except Exception as exc:
                log.warning("Watcher: %s", type(exc).__name__)

    def _start(self) -> None:
        paper.account()
        threading.Thread(target=self._warm, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _warm(self) -> None:
        try:
            if universe.classify():
                self._lists_at, self._book_key = time.time(), ()
            self._search_book()  # so the first search is instant
        except Exception as exc:
            log.warning("Search list: %s", type(exc).__name__)

    def _close(self) -> None:
        self._stop.set()

    def _connections(self) -> dict:
        token = vault.get("upstox_token")
        expiry = feeds.token_expiry(token) if token else 0
        return {"upstox": bool(token), "upstox_days": round((expiry - time.time()) / 86400) if expiry else None,
                "kite": kite.connected(), "plans": {p: {"keys": kite.has_keys(p), "on": kite.connected(p)} for p in kite.PLANS}, "login": dict(login.status),
                "vault": vault.persistent(), "callback": f"http://127.0.0.1:{config.get('kite_callback_port')}/kite"}

    # ---------- screen state ----------

    @call
    def boot(self):
        return {"version": __version__, "segments": universe.SEGMENTS, "settings": config.load(), "limits": {k: list(v[1:]) for k, v in config.SPEC.items()},
                "strategies": [{"key": s.key, "label": s.label, "family": s.family, "idea": s.idea} for s in LIBRARY],
                "styles": {k: s.label for k, s in plan.STYLES.items()}, "rates": costs.RATES_AS_OF, "power_allowed": self._allow_power, "backtest_years": [FIRST_YEAR, clock.now().year]}

    @call
    def state(self, since=0):
        feed = feeds.active()
        found = feeds.quotes([indices.NIFTY, indices.SENSEX], 5 if feed.realtime else 90)
        feed = feeds.active()  # Upstox may have just taken over
        tick = found["^NSEI"].ts if "^NSEI" in found else 0
        top = [(label, indices.settled(i, found.get(i["symbol"]))) for label, i in (("NIFTY 50", indices.NIFTY), ("SENSEX", indices.SENSEX))]
        with self._lock:
            fresh = [n for n in self._notices if n["id"] > int(since)]
        out = {"power": guard.power_on(), "halted": guard.halted(), **_market(found.get("^NSEI")), "feed": feed.name, "feed_short": feed.short, "feed_note": feeds.standby(),
               "tick_at": tick, "tick_age": time.time() - tick if tick else None, "feed_label": feed.label, "realtime": feed.realtime, "feed_error": feed.ready() or feeds.last_error, "job": scanner.job.snapshot(), "notices": fresh,
               "scan_at": scanner.current.at, "momentum_at": momentum.changed, "backtest_at": scanner.last_backtest.get("at", 0), "connections": self._connections(),
               "lists_at": self._lists_at, "fetch_at": scanner.last_fetch.get("at", 0), "indices": [
                   {"label": label, "price": v[0] if v else None, "day": v[1] if v else None} for label, v in top]}
        try:
            if guard.power_on():
                acct = self._live_account()
                out["money"] = {"cash": acct["funds"]["available"], "total": acct["total"], "pnl": None}
            else:
                acct = paper.summary(self._lookup)
                out["money"] = {"cash": acct["available"], "total": acct["total"], "pnl": acct["pnl"]}
        except KNOWN as exc:
            out["money"], out["money_error"] = None, str(exc)
        return out

    # ---------- lists and search ----------

    @call
    def listing(self, segment):
        """Everything in a section, before any analysis."""
        return {"day": universe.latest_bhav()["day"], "rows": [_brief(r) for r in universe.members(_segment(segment))]}

    @call
    def indices(self):
        return indices.rows()

    @call
    def index_detail(self, name):
        if not isinstance(name, str) or len(name) > 100:
            raise ValueError("Unknown index")
        return indices.detail(name)

    @call
    def preview(self, symbol):
        """What is known about something that has not been analysed."""
        symbol = _symbol(symbol)
        row = next((r for r in self._search_book() if r["symbol"] == symbol and r["kind"] != "index"), None)
        if not row:
            raise ValueError("That security is not trading on NSE")
        out = {"row": {**row, "owned": symbol in self._owned()}, "candles": []}
        if row["kind"] in ("equity", "etf"):
            f = prices.load([symbol]).get(symbol)
            if f is not None:
                out["candles"] = [[d.date().isoformat(), *(round(float(x), 2) for x in v[:4]), int(v[4])] for d, v in zip(f.index[-260:], f.iloc[-260:].to_numpy())]
        return out

    @call
    def search(self, text):
        words = str(text)[:60].lower().split()
        if not words:
            return []
        whole, found = " ".join(words), []
        for n, r in enumerate(self._search_book()):
            symbol, name = r["symbol"].lower(), r["name"].lower()
            if symbol == whole or name == whole or (r["kind"] == "index" and whole in name.split()):
                rank = 0
            elif symbol.startswith(whole):
                rank = 1
            elif name.startswith(whole):
                rank = 2
            elif all(any(p.startswith(w) for p in re.split(r"[^a-z0-9.&]+", name)) for w in words):
                rank = 3
            elif all(w in name or w in symbol for w in words):
                rank = 4
            else:
                continue
            found.append((rank, n, r))
        return [r for _, _, r in sorted(found, key=lambda x: x[:2])[:12]]

    @call
    def fetch_market(self):
        def work():
            scanner.fetch_market()
            with self._lock:
                self._directory_day, self._book_key = "", ()
        return scanner.job.start("fetch", work)

    @call
    def fetch_result(self):
        return scanner.last_fetch or None

    @call
    def stop_job(self):
        scanner.job.stop()

    # ---------- analysis ----------

    @call
    def scan(self, segment, count, sector=""):
        segment, count, sector = _segment(segment), _count(count), _sector(sector)
        owned = self._owned()

        def work():
            scanner.scan(segment, count, sector, owned)
            threading.Thread(target=scanner.warm_ai, daemon=True).start()
        return scanner.job.start("scan", work)

    @call
    def analyse_one(self, segment, symbol):
        segment, symbol, owned = _segment(segment), _symbol(symbol), self._owned()
        return scanner.job.start("scan", lambda: scanner.scan(segment, 0, "", owned, symbol))

    @call
    def results(self):
        s = scanner.current
        return {"segment": s.segment, "at": s.at, "rows": s.rows, "day": s.panel.close.index[-1].date().isoformat() if s.panel is not None else None}

    @call
    def detail(self, symbol):
        return scanner.detail(_symbol(symbol))

    @call
    def ask_ai(self, symbol):
        return scanner.ask_ai(_symbol(symbol))

    @call
    def ai_ready(self, symbol):
        return scanner.notes.get(_symbol(symbol))

    @call
    def models(self):
        return brain.models()

    @call
    def quote(self, symbol):
        item = self._item(symbol)
        q = feeds.quotes([item]).get(symbol)
        if not q:
            return None
        out = q.dict()
        if q.bids and q.asks:  # who is leaning on the order book right now
            b, a = sum(x[1] for x in q.bids), sum(x[1] for x in q.asks)
            (bp, bq), (ap, aq) = q.bids[0], q.asks[0]
            out.update(imbalance=(b - a) / (b + a), micro=(bp * aq + ap * bq) / (aq + bq), spread_bps=1e4 * (ap - bp) / ((ap + bp) / 2))
        return out

    @call
    def size(self, symbol, price, stop):
        item, price, stop = self._item(symbol), _price(price), _price(stop)
        if price is None:
            raise ValueError("Enter a price")
        total, cash = self._capital()
        if stop is None:
            return {"qty": int(min(total * config.get("max_position_pct") / 100, cash) / price), "limit": "maximum position"}
        return plan.size(price, stop, total, cash, config.get("risk_per_trade_pct"), config.get("max_position_pct"), item.get("turnover", 0))

    # ---------- backtest ----------

    @call
    def backtest(self, segment, count, sector="", options=None):
        segment, count, sector = _segment(segment), _count(count), _sector(sector)
        if count > MOST_BACKTEST:
            raise ValueError(f"A backtest can use up to {MOST_BACKTEST} stocks")
        if segment in ("bond", "mf", "new"):
            raise ValueError("Backtests need years of daily trading: use a stock or ETF section")
        shape = {"enter": (0.5, 0.95, float), "max_positions": (1, 50, int), "stop_atr": (0.5, 8, float), "target_r": (0.5, 8, float), "max_days": (2, 250, int),
                 "risk_pct": (0.1, 5, float)}
        options = dict(options or {})
        years, this_year = options.pop("years", None), clock.now().year
        if years is not None:
            if not isinstance(years, (list, tuple)) or len(years) != 2 or any(isinstance(y, bool) or y != int(y) for y in years):
                raise ValueError("Choose a start year and an end year")
            years = (int(years[0]), int(years[1]))
            if not FIRST_YEAR <= years[0] <= years[1] <= this_year:
                raise ValueError(f"Choose years from {FIRST_YEAR} to {this_year}, with the start before the end")
        clean = {"exits": options.pop("exits", "positional")}
        if clean["exits"] not in ("fixed", "short", "swing", "positional"):
            raise ValueError("Unknown exit rule")
        for k, v in options.items():
            if k not in shape or isinstance(v, bool) or not isinstance(v, (int, float)) or not shape[k][0] <= v <= shape[k][1]:
                raise ValueError(f"Check the value for {k.replace('_', ' ')}")
            clean[k] = shape[k][2](v)
        return scanner.job.start("backtest", lambda: scanner.run_backtest(segment, count, sector, clean, years))

    @call
    def backtest_result(self):
        return scanner.last_backtest or None

    # ---------- TEST account ----------

    @call
    def portfolio(self):
        if guard.power_on():
            acct = self._live_account(force=True)
            return {"power": True, **acct, "orders": kite.orders(), "gtts": kite.gtts()}
        return {"power": False, **paper.summary(self._lookup), "orders": db.rows("SELECT * FROM orders ORDER BY id DESC LIMIT 200")}

    @call
    def test_order(self, symbol, side, qty, kind, limit, product, stop, target):
        if guard.power_on():
            raise ValueError("You are in POWER mode")
        if isinstance(qty, bool) or not isinstance(qty, (int, float)):
            raise ValueError("Enter a quantity")
        return paper.place(self._item(symbol), side, float(qty), kind, _price(limit), product, _price(stop), _price(target))

    @call
    def test_cancel(self, order_id):
        paper.cancel(int(order_id))

    @call
    def test_exits(self, symbol, stop, target):
        paper.set_exits(_symbol(symbol), _price(stop), _price(target))

    @call
    def test_reset(self, phrase):
        if phrase != "RESET":
            raise ValueError("Type RESET to clear the TEST account")
        paper.reset()

    # ---------- momentum, virtual money only ----------

    def _group(self, x) -> str:
        if x not in momentum.GROUPS:
            raise ValueError("Momentum covers mid and small caps only")
        return x

    @call
    def momentum(self, segment):
        return momentum.view(self._group(segment), self._lookup)

    @call
    def momentum_update(self, segment):
        segment = self._group(segment)
        if guard.power_on():
            raise ValueError("Momentum uses virtual money. Switch to TEST first")

        def work():
            scanner.job.say("Ranking a year of prices")
            momentum.update(segment, scanner.job.tick)
        return scanner.job.start("momentum", work)

    @call
    def momentum_reset(self, segment, phrase):
        if phrase != "RESET":
            raise ValueError("Type RESET to clear this pot")
        if scanner.job.snapshot()["running"]:
            raise ValueError("Something is still running. Let it finish first")
        momentum.reset(self._group(segment))

    # ---------- POWER account ----------

    @call
    def power(self, on, phrase=""):
        if on and not self._allow_power:
            raise ValueError("Real trading only works in the desktop app")
        guard.set_power(on is True, str(phrase))
        self._live_at = 0

    @call
    def halt(self):
        return guard.halt()

    @call
    def prepare_order(self, symbol, side, qty, kind, limit, product, stop, target):
        item = self._item(symbol)
        q = feeds.quotes([item], 1.0).get(symbol)
        return guard.prepare(item, side, qty, kind, _price(limit), product, _price(stop), _price(target), q)

    @call
    def confirm_order(self, ticket):
        out = guard.confirm(str(ticket))
        self._live_at = 0
        return out

    @call
    def cancel_live(self, variety, order_id):
        kite.cancel_order(str(variety), str(order_id))
        db.log_live("cancel", {"order_id": str(order_id)})

    # ---------- settings ----------

    @call
    def save_settings(self, changes):
        if not isinstance(changes, dict) or len(changes) > 40:
            raise ValueError("Nothing to save")
        if changes.get("feed") in feeds.FEEDS and changes["feed"] != config.get("feed"):
            problem = feeds.FEEDS[changes["feed"]].ready()
            if problem:
                raise ValueError(problem)
            if changes["feed"] == "kite":  # a free key signs in fine but has no prices: find out now
                try:
                    feeds.FEEDS["kite"].quotes([indices.NIFTY])
                except NetError as exc:
                    raise ValueError(str(exc)) from None
        plan = changes.get("kite_plan")
        if plan in kite.PLANS and plan != config.get("kite_plan"):
            if not kite.has_keys(plan):
                raise ValueError(f"Save your {plan.title()} app's key and secret first")
            if guard.power_on():  # never carry real trading across to another key
                guard.set_power(False)
        out = config.update(changes)
        if "feed" in changes:
            feeds.reset()
        if "kite_plan" in changes:
            self._live_at = 0
        return out

    @call
    def save_key(self, name, value):
        value = str(value).strip()
        if name not in KEY_SHAPES or not KEY_SHAPES[name].match(value):
            raise ValueError("That does not look right. Copy the whole value again")
        if name == "upstox_token":
            old = vault.get(name)
            vault.put(name, value)
            try:
                found = feeds.FEEDS["upstox"].quotes([indices.NIFTY])
            except NetError as exc:
                vault.put(name, old) if old else vault.drop(name)
                raise ValueError(f"Upstox did not accept it: {exc}") from None
            if not found:
                raise ValueError("Saved, but Upstox sent no prices. Try again when the market is open")
            if config.get("feed") == "public":
                config.update({"feed": "upstox"})
        else:
            if name.endswith("_api_key") and vault.get(name) not in (None, value):
                self._leave_kite("connect" if "connect" in name else "personal")
            vault.put(name, value)
        feeds.reset()

    @call
    def forget_key(self, name):
        if name == "upstox_token":
            gone = vault.drop(name)
            if config.get("feed") == "upstox":
                config.update({"feed": "public"})
        elif name in ("kite", "kite_connect"):
            plan = "connect" if name == "kite_connect" else "personal"
            self._leave_kite(plan)
            gone = kite.forget(plan)
            if plan == "connect" and config.get("feed") == "kite":
                config.update({"feed": "public" if feeds.FEEDS["upstox"].ready() else "upstox"})
        else:
            raise ValueError("Unknown key")
        feeds.reset()
        if not gone:
            raise ValueError("Skymoney stopped using the key, but your system's password store did not delete it. Remove the Skymoney entries there yourself")

    def _leave_kite(self, plan: str) -> None:
        if guard.power_on() and plan in kite._same_app(None):
            guard.set_power(False)
        kite.logout(plan)

    @call
    def kite_login(self, plan):
        if plan not in kite.PLANS:
            raise ValueError("Unknown Zerodha app")
        webbrowser.open(login.begin(config.get("kite_callback_port"), plan))

    @call
    def feed_check(self):
        """Fetch two prices right now, to prove where they come from and how old they are."""
        feed, items = feeds.active(), [indices.NIFTY, self._item("RELIANCE")]
        problem = feed.ready()
        if problem:
            raise ValueError(problem)
        got = feed.quotes(items)
        return {"label": feed.label, "note": feeds.standby(), "rows": [{"name": i["name"], "price": got[i["symbol"]].price, "at": got[i["symbol"]].ts,
                "age": time.time() - got[i["symbol"]].ts} for i in items if i["symbol"] in got]}

    @call
    def open_link(self, kind, symbol=""):
        """Opens the normal browser, only at addresses built here."""
        fixed = {"upstox_token": "https://account.upstox.com/developer/apps", "upstox_signup": "https://upstox.com/open-demat-account/",
                 "kite_apps": "https://developers.kite.trade/apps", "kite": "https://kite.zerodha.com/", "coin": "https://coin.zerodha.com/"}
        if kind == "cdsl":
            url, self._cdsl = self._cdsl, ""
            if not url.startswith("https://kite.zerodha.com/connect/portfolio/authorise/"):
                raise ValueError("That approval link has expired")
        elif kind in fixed:
            url = fixed[kind]
        elif kind in ("screener", "nse"):
            s = urlquote(_symbol(symbol), safe="")
            url = f"https://www.screener.in/company/{s}/" if kind == "screener" else f"https://www.nseindia.com/get-quotes/equity?symbol={s}"
        else:
            raise ValueError("Unknown link")
        webbrowser.open(url)

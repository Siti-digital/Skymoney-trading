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

from . import __version__, bot, brain, clock, config, db, desktop, edition, holding, momentum, movers, reviews, scanner, scorecard, today, vault
from .analysis import plan, ranges
from .analysis.strategies import LIBRARY
from .automation import accounts, execution, market_days, proposals, research, runner, store
from .broker import costs, guard, kite, login, paper
from .data import chart, feeds, indices, news, prices, universe
from .microstructure import recorder
from .money import rupees
from .net import NetError

log = logging.getLogger("skymoney")
SYMBOL = re.compile(r"^[A-Z0-9&_-]{1,30}$")
MOST = 10_000
SHORT_NOTE = "Same-day short sales like this lost about 0.1% per trade after costs from 2018 to 2026, when tested on thousands of falling shares. Use Sell as a warning to stay out, and try short sales with TEST money first."
SHORT_RANGE_NOTE = "They describe the mood right now. On past prices they did not predict the next move: shares with a Buy rose about as often as shares with a Sell."  # diary, test 12
MOST_BACKTEST = 1000
# Shown beside the speedometer and the switch for short sales. From tests 17 and 18 in docs/experiments.md
GAUGE_NOTE = "Tested on daily candles over about four years, up to December 2026. In the 60 trading days after 80% or more, shares beat the others of their section by 0.1% in large caps, 1.0% in mid caps and 1.4% in small caps, before costs. After 65 to 80% it was -0.2%, +0.3% and +0.7%. The differences are small and changed from year to year, so Strong Buy is a word for many votes, not a promise."
SHORT_TEST = "Tested on 45 trading days up to 29 December 2026: short sales with a stop loss and a target lost 0.22% to 0.26% a trade after costs in large, mid and small caps. Before costs they gained 0.02% to 0.05%, and costs are about 0.3%. An older test of 45,581 short sales from 2018 to 2026 lost money too. So they use TEST money only."
FIRST_YEAR = 2008  # the company lists start here
KNOWN = (ValueError, RuntimeError, NetError, brain.BrainError, kite.KiteError, guard.GuardError)
KEY_SHAPES = {
    "upstox_token": re.compile(r"^[A-Za-z0-9_\-.=]{20,4000}$"),
    "kite_api_key": re.compile(r"^[A-Za-z0-9]{8,64}$"),
    "kite_api_secret": re.compile(r"^[A-Za-z0-9]{16,128}$"),
    "kite_connect_api_key": re.compile(r"^[A-Za-z0-9]{8,64}$"),
    "kite_connect_api_secret": re.compile(r"^[A-Za-z0-9]{16,128}$"),
    **{f"{who}_api_key": re.compile(r"^[A-Za-z0-9_\-.]{20,300}$") for who in brain.CLOUD},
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


def _view(x) -> str:
    if x and x not in ranges.RANGES:
        raise ValueError("Unknown range")
    return x or ""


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

    def __init__(self, allow_power: bool = True, web: bool = False):
        self._allow_power = allow_power and not edition.TEST_ONLY
        self._web = web  # opened in a browser on another computer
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
        self._answers: dict[str, dict] = {}  # what _soon() knows
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._desktop = lambda title, text: None  # Windows notifications, once there is an icon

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
        caps = universe.listed_equities() if self._directory_day != day else {}  # may download, so not while others wait for the lock
        with self._lock:
            if self._directory_day != day and caps:
                book = {}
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

    def _soon(self, name: str, work, wait: float = 0.4):
        """The newest answer of `work`, without ever holding up the screen: if it takes
        longer than `wait` it carries on in the background, and the last answer is shown."""
        with self._lock:
            slot = self._answers.setdefault(name, {"thread": None, "known": False, "value": None, "error": None})
            if slot["thread"] is None or not slot["thread"].is_alive():
                def run():
                    try:
                        value, error = work(), None
                    except KNOWN as exc:
                        value, error = None, exc
                    except Exception as exc:
                        log.warning("%s: %s", name, type(exc).__name__, exc_info=True)
                        value, error = None, RuntimeError("Something went wrong. The log file has the details")
                    slot.update(known=True, value=value, error=error)
                slot["thread"] = threading.Thread(target=run, daemon=True)
                slot["thread"].start()
            thread = slot["thread"]
        thread.join(wait if slot["known"] else 3.0)
        if slot["error"]:
            raise slot["error"]
        return slot["value"]

    def _forget_account(self) -> None:
        """Another account may be in use now, so never show the old one's money."""
        self._live, self._live_at = {}, 0
        with self._lock:
            self._answers.pop("Zerodha account", None)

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
        return {p["symbol"]: {"qty": p["qty"], "avg": p["avg"], "product": p["product"], "stop": p["stop"], "target": p["target"], "hit": p["hit"], "line": p["line"], "weight": 100 * p["value"] / max(acct["total"], 1)}
                for p in acct["positions"] if p["qty"] > 0}

    def _capital(self) -> tuple[float, float]:
        if guard.power_on():
            acct = self._live_account()
            return acct["total"], min(acct["funds"]["available"], config.get("power_max_order"))
        acct = paper.summary(self._lookup)
        return acct["total"], acct["available"]

    def _watch(self) -> None:
        """Background loop: fills TEST orders, watches exits, protects real buys."""
        caught_up, looked, told = False, None, set()

        def real():
            if kite.connected():
                for text in guard.protect_filled():
                    bad = any(x in text for x in ("FAILED", "NO STOP LOSS", "heck in Kite", "Place it in Kite"))
                    self._notify(text, "bad" if bad else "good")
                    runner.tell("Real money: act now" if bad else "Real money", text, "bad" if bad else "good")
                for text in guard.watch_exits():
                    self._notify(text, "bad")
                    runner.tell("Real money: act now", text, "bad")  # the window may be closed

        def pretend():
            nonlocal caught_up
            if not caught_up:
                n = paper.catch_up()
                caught_up = True
                if n:
                    self._notify(f"{n} TEST position{'s' if n > 1 else ''} hit a stop or target while the app was closed")
            before, rode = db.one("SELECT COALESCE(MAX(done),0) AS t FROM orders")["t"], {p["symbol"] for p in paper.positions() if p["hit"]}
            sales = lambda: {o["id"]: o for o in db.rows("SELECT * FROM orders WHERE status='PENDING' AND note LIKE ?", (f"{paper.CLOSED}%",))}  # noqa: E731
            if paper.step(self._lookup):
                for p in paper.positions():
                    if p["hit"] and p["symbol"] not in rode:
                        runner.tell(f"TEST: {p['symbol']} hit its target early", f"It is held on to gain more. It is {'bought back' if p['qty'] < 0 else 'sold'} if {'it closes below' if p['closing'] else 'the price turns to'} {rupees(p['stop'], 2)}", "good")
                for o in db.rows("SELECT * FROM orders WHERE done>? OR (done=? AND status!='PENDING') ORDER BY id DESC LIMIT 5", (before, before)):
                    if o["status"] == "FILLED":
                        text = f"TEST {o['side'].lower()} filled: {o['qty']:g} {o['symbol']} at {rupees(o['fill'], 2)}" + (f" ({o['note']})" if o["note"] != "Filled" else "")
                        self._notify(text)
                        if " hit" in o["note"] or o["note"].startswith(paper.CLOSED):
                            runner.tell(f"TEST: {o['symbol']} was sold", text, "good" if (o["pnl"] or 0) > 0 else "warn")
                    elif o["status"] == "REJECTED":
                        self._notify(f"TEST order for {o['symbol']} rejected: {o['note']}", "bad")
            now = sales()
            for i in now.keys() - told:
                runner.tell(f"TEST: {now[i]['symbol']} closed below its stop loss", "It is sold at the first price of the next trading day. To keep it, cancel the sale under Portfolio, Waiting orders", "warn")
            told.update(now)

        def monthly():
            nonlocal looked
            if looked != clock.last_close_time():
                looked = clock.last_close_time()
                for text in momentum.daily():
                    self._notify(text)
            filled = momentum.step(self._lookup)
            if filled:
                self._notify(f"Momentum: {filled} TEST order{'s' if filled > 1 else ''} done")

        checked = 0.0

        def shut():
            nonlocal checked
            if time.monotonic() - checked < (60 if clock.is_session_time() else 900) and checked:
                return
            checked = time.monotonic()
            sets = [{p["symbol"]: (p["qty"], "TEST") for p in paper.positions()} | {x["symbol"]: (x["qty"], "TEST") for x in db.rows("SELECT symbol, qty FROM mom_lots")}]
            if kite.connected():
                acct = self._live_account()
                sets.append({h["symbol"]: (h["qty"], "Real") for h in [*acct["holdings"], *acct["positions"]] if h["qty"]})
            items = {s: i for held in sets for s in held if (i := self._lookup(s)) and i["kind"] in ("equity", "etf")}
            quotes = feeds.quotes(list(items.values()), 60 if feeds.active().realtime else 240) if items else {}
            for held in sets:
                holding.locked(held, quotes, lambda title, text: runner.tell(title, text, "bad"))

        last = 0.0
        while not self._stop.wait(1):
            # Pretend stops follow streamed prices every second. The rest costs requests, so every third.
            whole = time.monotonic() - last >= 2.9
            if whole:
                last = time.monotonic()
            elif not feeds.streaming():
                continue
            for work in (real, pretend, monthly, shut) if whole else (pretend,):  # real money first, and a fault in one never stops the others
                try:
                    work()
                except Exception as exc:
                    log.warning("Watcher, %s: %s", work.__name__, type(exc).__name__)

    def _start(self) -> None:
        paper.account()
        feeds.start(self._stop)
        threading.Thread(target=self._warm, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=movers.loop, args=(self._stop,), daemon=True).start()
        threading.Thread(target=scorecard.loop, args=(self._stop, self._notify), daemon=True).start()
        bot.start(self._stop, self._notify, self._owned)
        runner.start(self._stop, self._lookup, lambda title, text: self._desktop(title, text))

    def _warm(self) -> None:
        try:
            if universe.classify():
                self._lists_at, self._book_key = time.time(), ()
            self._search_book()  # so the first search is instant
        except Exception as exc:
            log.warning("Search list: %s", type(exc).__name__)

    def _close(self) -> None:
        self._stop.set()

    def _doing(self) -> str:
        """The line in the menu of the icon beside the clock."""
        return runner.doing()

    def _unfinished(self) -> str:
        """What would be left undone by quitting now, or ""."""
        out = []
        if n := len(store.plans(None, "approved")) if config.get("auto_on") else 0:
            out.append(f"{n} trade{'s' if n > 1 else ''} you approved will not be sent")
        if db.one("SELECT 1 FROM protect WHERE status IN ('sending','searching','waiting')"):
            out.append("A real order may still fill, and its stop loss is only placed while Skymoney runs")
        if day := [p["symbol"] for p in store.plans(clock.now().date().isoformat(), "done") if p["mode"] == "power" and p["body"].get("product") == "MIS"]:
            out.append(f"{', '.join(day)}: bought for today only. Skymoney sells at the target or at 3:10 pm only while it runs")
        if scanner.job.snapshot()["running"]:
            out.append("The work that is running now will be lost")
        return ". ".join(out) + "." if out else ""

    def _connections(self) -> dict:
        token = vault.get("upstox_token")
        expiry = feeds.token_expiry(token) if token else 0
        return {"upstox": bool(token), "upstox_days": round((expiry - time.time()) / 86400) if expiry else None,
                "kite": kite.connected(), "plans": {p: {"keys": kite.has_keys(p), "on": kite.connected(p)} for p in kite.PLANS}, "login": dict(login.status),
                "ai": {who: bool(vault.get(f"{who}_api_key")) for who in brain.CLOUD}, "vault": vault.persistent(), "callback": f"http://127.0.0.1:{config.get('kite_callback_port')}/kite"}

    # ---------- screen state ----------

    @call
    def boot(self):
        return {"version": __version__, "segments": universe.SEGMENTS, "settings": config.load(), "limits": {k: list(v[1:]) for k, v in config.SPEC.items()},
                "strategies": [{"key": s.key, "label": s.label, "family": s.family, "idea": s.idea} for s in LIBRARY],
                "styles": {k: s.label for k, s in plan.STYLES.items()}, "periods": {k: {"label": s.label, "days": s.days} for k, s in plan.PERIODS.items()},
                "family": {k: list(v) for k, v in plan.FAMILY.items()}, "ranges": {k: {"label": r.label, "next": r.next, "candle": r.candle} for k, r in ranges.RANGES.items()}, "range_of": ranges.OF, "moods": ranges.MOODS, "spans": {k: v[1] > 0 for k, v in chart.SPANS.items()},
                "short_note": SHORT_NOTE, "gauge_note": GAUGE_NOTE, "short_test": SHORT_TEST, "short_range_note": SHORT_RANGE_NOTE, "ai": {k: {"label": c["label"], "maker": c["maker"]} for k, c in brain.CLOUD.items()}, "rates": costs.RATES_AS_OF, "power_allowed": self._allow_power, "test_only": edition.TEST_ONLY, "web": self._web, "backtest_years": [FIRST_YEAR, clock.now().year]}

    @call
    def state(self, since=0):
        both = (("NIFTY 50", indices.NIFTY), ("SENSEX", indices.SENSEX))
        self._soon("NSE's index file", lambda: indices.settled(indices.NIFTY, None))
        found = feeds.quotes([i for _, i in both], 5 if feeds.active().realtime else 90, wait=False)
        feed = feeds.active()  # Upstox may have just taken over
        tick = found["^NSEI"].ts if "^NSEI" in found else 0
        top = [(i["symbol"], label, indices.settled(i, found.get(i["symbol"]), look=False)) for label, i in both]
        with self._lock:
            fresh = [n for n in self._notices if n["id"] > int(since)]
        out = {"power": guard.power_on(), "halted": guard.halted(), **_market(found.get("^NSEI")), "feed": feed.name, "feed_short": feed.short, "feed_note": feeds.standby(),
               "tick_at": tick, "tick_age": time.time() - tick if tick else None, "feed_label": feed.label, "realtime": feed.realtime, "feed_error": feed.ready() or feeds.last_error, "job": scanner.job.snapshot(), "notices": fresh, "alarms": list(guard.alarms.items()), "score": dict(scorecard.board),
               "scan_at": scanner.current.at, "momentum_at": momentum.changed, "backtest_at": scanner.last_backtest.get("at", 0), "review_at": scanner.last_review.get("at", 0), "movers_at": movers.board["at"], "checked_at": scanner.board["at"], "ranged": dict(scanner.ranged_last), "connections": self._connections(),
               "auto": {"on": config.get("auto_on"), "mode": config.get("auto_mode"), "changed": store.changed, "unseen": store.unseen(), "waiting": len(store.plans(None, "waiting")), "real": execution.allowed(), "doing": runner.doing()},
               "lists_at": self._lists_at, "fetch_at": scanner.last_fetch.get("at", 0), "stream": feeds.streaming(), "indices": [
                   {"symbol": symbol, "label": label, "price": v[0] if v else None, "day": v[1] if v else None} for symbol, label, v in top]}
        def power():
            acct = self._live_account()
            return {"cash": acct["funds"]["available"], "total": acct["total"], "pnl": None}

        def test():
            acct = paper.summary(self._lookup)
            return {"cash": acct["available"], "total": acct["total"], "pnl": acct["pnl"]}
        try:
            out["money"] = self._soon("Zerodha account", power) if out["power"] else self._soon("TEST account", test)
            if out["money"] is None:
                out["money_error"] = "Loading your account"
        except KNOWN as exc:
            out["money"], out["money_error"] = None, str(exc)
        return out

    def _priced(self, symbol) -> dict | None:
        """A share by symbol, or an index by name or ticker."""
        name = str(symbol)[:60].lower()
        found = next((i for i in indices.LIVE if name in (i["name"].lower(), i["symbol"].lower())), None)
        return found or self._directory.get(symbol) or (self._lookup(symbol) if SYMBOL.match(str(symbol)) else None)

    @call
    def ticks(self, symbols):
        """The newest known prices of what is on screen. Asked several times a second, so
        it answers from memory: {symbol: [price, day change in %, when it traded]}."""
        if not isinstance(symbols, list):
            raise ValueError("Unknown symbols")
        feed = feeds.active()
        if not feed.realtime or feed.ready():
            return {"stream": False, "prices": {}}
        names = {s: i for s in ["^NSEI", *symbols[:150]] if isinstance(s, str) and (i := self._priced(s)) and i["kind"] in ("equity", "etf", "index")}
        found = feeds.quotes(list({i["symbol"]: i for i in names.values()}.values()), 3.0 if feed.name != "upstox" or feed.room() > 700 else 12.0, wait=False)
        out = {}
        for name, i in names.items():
            q = found.get(i["symbol"])
            if q:
                v = indices.settled(i, q, look=False) if i["kind"] == "index" else (q.price, 100 * (q.price / q.prev_close - 1) if q.prev_close else None)
                out[name] = [v[0], v[1], q.ts]
        nifty = found.get("^NSEI")
        return {"stream": feeds.streaming(), "tick_at": nifty.ts if nifty else 0, "tick_age": time.time() - nifty.ts if nifty else None, "prices": out}

    # ---------- top performers, charts and news ----------

    @call
    def movers(self, fresh=False):
        if fresh is True:
            movers.refresh()
        out, seen = movers.view(), scanner.verdicts()
        for part in (out["today"], out["before"]):
            for side in ("up", "down") if part else ():
                for r in part[side]:
                    r["verdict"], r["seen_in"] = seen.get(r["symbol"], (None, None))
        return {**out, "checked": dict(scanner.board)}

    @call
    def analyse_movers(self):
        """Analyse only the shares now shown in Top performers."""
        shown, most, owned, view = movers.view(), config.get("movers_show"), self._owned(), ranges.MOODS[config.get("mood")]
        names = [r["symbol"] for part in (shown["today"], shown["before"]) if part for side in ("up", "down") for r in part[side][:most]]
        if not names:
            raise ValueError("The lists are still empty. Try again in a moment")

        def work():
            scanner.scan_movers(names, owned, view)
            threading.Thread(target=scanner.warm_ai, args=(True,), daemon=True).start()
        return scanner.job.start("movers", work)

    @call
    def market_news(self):
        return news.market()

    @call
    def chart(self, kind, symbol, span):
        """Candles for any instrument, with your own orders and exits to draw on them."""
        if kind == "index":
            item = next((i for i in indices.LIVE if i["name"].lower() == str(symbol)[:100].lower()), None)
            if not item:
                raise ValueError("This index has no price chart")
            return {**chart.candles(item, span), "marks": None}
        item = self._item(symbol)
        return {**chart.candles(item, span), "marks": self._marks(item["symbol"])}

    def _marks(self, symbol: str) -> dict | None:
        """Where you got in, where you get out, and what is still waiting."""
        out = {"entry": None, "stop": None, "target": None, "qty": 0, "opened": None, "orders": []}
        try:
            if guard.power_on():
                acct = self._live_account()
                own = next((h for h in [*acct["holdings"], *acct["positions"]] if h["symbol"] == symbol), None)
                if own:
                    out.update(entry=own["avg"], qty=own["qty"], **{k: (self._owned().get(symbol) or {}).get(k) for k in ("stop", "target")})
                out["orders"] = [{"side": o["transaction_type"], "price": o["trigger_price"] or o["price"], "qty": o["quantity"]} for o in kite.orders()
                                 if kite.plain_symbol(o["tradingsymbol"]) == symbol and o["status"] in ("OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED") and (o["price"] or o["trigger_price"])]
            else:
                own = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,))
                if own:
                    out.update(entry=own["avg"], stop=own["stop"], target=own["target"], qty=own["qty"], opened=own["opened"])
                out["orders"] = [{"side": o["side"], "price": o["price"], "stop": o["stop"], "target": o["target"], "qty": o["qty"]}
                                 for o in db.rows("SELECT * FROM orders WHERE symbol=? AND status='PENDING'", (symbol,))]
        except KNOWN as exc:
            log.warning("Chart lines: %s", type(exc).__name__)
        return out if out["qty"] or out["orders"] else None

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
        out = {"row": {**row, "owned": symbol in self._owned(), "closing": row["kind"] == "equity" and universe.swings(symbol)}, "candles": [], "trades": store.for_share(symbol, self._mode())}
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
        owned, view = self._owned(), ranges.MOODS[config.get("mood")]

        def work():
            scanner.scan(segment, count, sector, owned, view=view)
            threading.Thread(target=scanner.warm_ai, daemon=True).start()
        return scanner.job.start("scan", work)

    @call
    def analyse_one(self, segment, symbol):
        segment, symbol, owned = _segment(segment), _symbol(symbol), self._owned()
        view = ranges.MOODS[config.get("mood")]
        return scanner.job.start("scan", lambda: scanner.scan(segment, 0, "", owned, symbol, view))

    @call
    def analyse_range(self, symbol, period):
        """Run the strategies again for one share, on the candles that suit a holding time."""
        symbol, owned = _symbol(symbol), self._owned()
        if period not in plan.EVERY:
            raise ValueError("Unknown holding time")
        return scanner.job.start("range", lambda: scanner.analyse_range(symbol, ranges.of(period), owned))

    @call
    def results(self):
        s = scanner.current
        return {"view": scanner.about(s), "segment": s.segment, "at": s.at, "rows": s.rows, "day": s.panel.close.index[-1].date().isoformat() if s.panel is not None else None}

    @call
    def detail(self, symbol, on_board=False, view=""):
        """`on_board`: the answer from Top performers, not the one from a section. `view`: the
        same share analysed on another range."""
        out = scanner.detail(_symbol(symbol), on_board is True, _view(view)) | {"trades": store.for_share(symbol, self._mode()), "closing": self._extra(lambda: universe.swings(symbol))}
        try:
            out["mine"] = self._mine(out["row"])
        except KNOWN as exc:  # an account that cannot be read must not hide the analysis
            log.info("Trade size: %s", type(exc).__name__)
        return out

    @call
    def ask_ai(self, symbol, on_board=False, view=""):
        return scanner.ask_ai(_symbol(symbol), on_board is True, _view(view))

    @call
    def ai_ready(self, symbol, on_board=False, view=""):
        return scanner.ai_note(_symbol(symbol), on_board is True, _view(view))

    @call
    def models(self):
        return brain.models()

    @call
    def ollama(self, start=False):
        """Is the local AI running, and what can it run? Starts it when asked."""
        return brain.start_ollama() if start is True else brain.ollama()

    @call
    def cloud_models(self, who):
        if who not in brain.CLOUD:
            raise ValueError("Unknown AI company")
        return brain.cloud_models(who)

    @call
    def quote(self, symbol):
        item = self._priced(symbol)
        if not item:
            raise ValueError("That security is not trading on NSE")
        q = feeds.quotes([item], 3.0, wait=False).get(item["symbol"])
        return q.dict() if q else None

    @call
    def order_book(self, symbol, qty=None):
        """Who is waiting to buy and sell. For reading, and never a reason to trade by itself."""
        item, feed = self._item(symbol), feeds.active()
        if item["kind"] not in ("equity", "etf"):
            raise ValueError("Only shares and ETFs have an order book here")
        qty = qty if isinstance(qty, (int, float)) and not isinstance(qty, bool) and 0 < qty <= 1e8 else None
        q = feeds.quotes([item], 3.0, wait=False).get(symbol)
        out = recorder.view(symbol, q, qty) if feed.realtime else {"ok": False, "why": "The free delayed prices have no order book. Connect Upstox in Settings, it is free", "bids": [], "asks": [], "at": 0}
        return {**out, "price": q.price if q else None, "source": feed.short, "day": recorder.five(symbol) if out["ok"] else []}

    @call
    def size(self, symbol, price, stop, short=False, target=None, product="CNC"):
        """How many shares fit this account, and what a trade of that size costs."""
        item, price, stop = self._item(symbol), _price(price), _price(stop)
        if price is None:
            raise ValueError("Enter a price")
        total, cash = self._capital()
        if stop is None:
            out = {"qty": int(min(total * config.get("max_position_pct") / 100, cash) / price), "limit": "maximum position"}
        else:
            out = plan.size(price, stop, total, cash, config.get("risk_per_trade_pct"), config.get("max_position_pct"), item.get("turnover", 0),
                            "SELL" if short is True else "BUY")
        return {**out, "cost": self._weigh(item, out["qty"] * price, price, _price(target), product)}

    def _weigh(self, item: dict, value: float, price: float, target: float | None, product) -> dict | None:
        """Costs of a trade of this exact size, beside the typical trade the plans were made for."""
        if value <= 0 or item["kind"] in ("mf", "bond"):
            return None
        product = "MIS" if product == "MIS" else "CNC"
        gain = 100 * abs(target / price - 1) if target else None
        return {**costs.weigh(item["kind"], product, value, config.get("slippage_bps"), gain), "typical": scanner.TYPICAL_TRADE, "typical_pct": round(100 * scanner.cost_of(item["kind"], product), 3)}

    @call
    def trade_cost(self, symbol, qty, price, target=None, product="CNC"):
        """The same for a number of shares you typed yourself."""
        item, price, target = self._item(symbol), _price(price), _price(target)
        if price is None or isinstance(qty, bool) or not isinstance(qty, (int, float)) or not 0 < qty <= 1e8:
            return None
        return self._weigh(item, qty * price, price, target, product)

    def _mine(self, row: dict) -> dict | None:
        """What the engine's plan means for the account in use. A plan that pays for a trade of
        50,000 rupees may lose in a small account, and then a Buy is only something to watch."""
        p = scanner.offer(row)
        if row["owned"] or not p or row["kind"] not in ("equity", "etf") or row["action"] != "BUY":
            return None
        item, price = self._item(row["symbol"]), row["price"]
        total, cash = self._capital()
        fits = plan.size(price, p["stop"], total, cash, config.get("risk_per_trade_pct"), config.get("max_position_pct"), row["turnover"])
        cost = self._weigh(item, fits["qty"] * price, price, p["target"], "MIS" if p["style"] == "intraday" else "CNC")
        out = {"qty": fits["qty"], "limit": fits["limit"], "cost": cost}
        if cost:
            out["ev_pct"] = round(p["ev_pct"] + cost["typical_pct"] - cost["pct"], 2)
            if p["ev_pct"] > 0 and (cost["small"] or out["ev_pct"] <= 0):
                out["action"] = "WATCH"
                out["why"] = f"A Buy for a larger trade, but too small for this account to be worth it: {fits['qty']:,} share{'s' if fits['qty'] != 1 else ''} for {rupees(cost['value'])} would cost {cost['pct']:.1f}% to buy and sell"
        return out

    # ---------- backtest ----------

    @call
    def backtest(self, segment, count, sector="", options=None):
        segment, count, sector = _segment(segment), _count(count), _sector(sector)
        if count > MOST_BACKTEST:
            raise ValueError(f"A backtest can use up to {MOST_BACKTEST} stocks")
        if segment in ("bond", "mf", "new"):
            raise ValueError("Backtests need years of daily trading: use a stock or ETF section")
        shape = {"enter": (0.5, 0.95, float), "max_positions": (1, 50, int), "stop_atr": (0.5, 8, float), "target_r": (0.5, 8, float), "max_days": (2, 250, int), "capital": (5_000, 1e8, float),
                 "risk_pct": (0.1, 5, float), "futures": (500, 10_000, int)}
        options = dict(options or {})
        trail, ride, closing = (options.pop(k, False) is True for k in ("trail", "ride", "closing"))
        years, this_year = options.pop("years", None), clock.now().year
        if years is not None:
            if not isinstance(years, (list, tuple)) or len(years) != 2 or any(isinstance(y, bool) or y != int(y) for y in years):
                raise ValueError("Choose a start year and an end year")
            years = (int(years[0]), int(years[1]))
            if not FIRST_YEAR <= years[0] <= years[1] <= this_year:
                raise ValueError(f"Choose years from {FIRST_YEAR} to {this_year}, with the start before the end")
        if intraday := scanner.mood() != ranges.LONG:
            options = {k: v for k, v in options.items() if k in ("enter", "max_positions", "risk_pct", "futures", "capital")}
        usual = scanner.usual_hold(segment)
        # The diary tested six months as the positional plan, so a backtest starts on that one.
        clean = {"exits": options.pop("exits", None) or (usual if usual and usual != "6M" else "positional")}
        if clean["exits"] not in ("fixed", *plan.EVERY) or clean["exits"] == "intraday":
            raise ValueError("Unknown exit rule")
        for k, v in options.items():
            if k not in shape or isinstance(v, bool) or not isinstance(v, (int, float)) or not shape[k][0] <= v <= shape[k][1]:
                raise ValueError(f"Check the value for {k.replace('_', ' ')}")
            clean[k] = shape[k][2](v)
        if trail:
            clean |= {"trail_start": config.get("trail_start"), "trail_gap": config.get("trail_gap")}
        if ride:
            clean |= {"ride_gap": config.get("trail_gap"), "ride_room": config.get("ride_room")}
        if closing and not intraday:
            clean["close_line"] = config.get("closing_line")
        if intraday:
            clean.pop("exits")
            return scanner.job.start("backtest", lambda: scanner.run_day_backtest(segment, count, sector, clean))
        return scanner.job.start("backtest", lambda: scanner.run_backtest(segment, count, sector, clean, years))

    @call
    def backtest_result(self):
        return scanner.last_backtest or None

    # ---------- TEST account ----------

    @call
    def portfolio(self):
        if guard.power_on():
            acct, plans, owned = self._live_account(force=True), {r["symbol"]: r for r in db.rows("SELECT * FROM live_plans")}, self._owned()
            orders = kite.orders()
            guards = {o["tradingsymbol"]: o["trigger_price"] for o in orders if o["order_type"] in guard.STOPS and o["product"] == "MIS" and o["status"] not in guard.FINAL}
            for h in [*acct["holdings"], *acct["positions"]]:
                kept, exits = plans.get(h["symbol"]), owned.get(h["symbol"], {}) if h["product"] != "MIS" else {"stop": guards.get(h["tradingsymbol"])}
                h.update(plan=holding.describe(kept["body"], kept["at"]) if kept and h["product"] != "MIS" else None, stop=exits.get("stop"), target=exits.get("target"))
            held = [*acct["holdings"], *acct["positions"]]
            return {"power": True, "badges": self._badges([h["symbol"] for h in held]), **acct, "orders": orders, "gtts": kite.gtts(), "day": self._extra(lambda: today.power(acct)), "review": reviews.view("power", held)}
        acct = paper.summary(self._lookup)
        return {"power": False, "badges": self._badges([p["symbol"] for p in acct["positions"]]), **acct, "day": self._extra(lambda: today.test(acct, self._lookup)), "review": reviews.view("test", acct["positions"]), "orders": db.rows("SELECT * FROM orders ORDER BY id DESC LIMIT 200")}

    def _badges(self, symbols) -> dict[str, dict]:
        """The size group of each share, for the small signs on screen. The first time it may still
        be loading, and then the screen asks again."""
        try:
            known = self._soon("badges", universe.badges, 2.0)
        except KNOWN:
            known = None
        return {s: known[s] for s in symbols if s in known} if known else {}

    @staticmethod
    def _extra(work):
        """Something nice to have: when it cannot be worked out, the page opens without it."""
        try:
            return work()
        except Exception as exc:
            log.warning("Day's profit: %s", type(exc).__name__)
            return None

    @call
    def test_order(self, symbol, side, qty, kind, limit, product, stop, target, why=None, short=False, trail=False, closing=False):
        if guard.power_on():
            raise ValueError("You are in POWER mode")
        if isinstance(qty, bool) or not isinstance(qty, (int, float)):
            raise ValueError("Enter a quantity")
        return self._by_hand("test", symbol, side, short is True, lambda: paper.place(self._item(symbol), side, float(qty), kind, _price(limit), product, _price(stop), _price(target), holding.clean(why), short is True, trail is True, closing is True))

    def _mode(self) -> str:
        return "power" if guard.power_on() else "test"

    def _by_hand(self, mode: str, symbol: str, side: str, short: bool, send) -> dict:
        """Send an order of yours. An approved trade of the automation for the same thing is taken
        over first, so that it cannot be ordered twice. If yours is refused, it counts again."""
        taken = store.take_over(mode, symbol, side, short)
        try:
            out = send()
        except guard.Unsure:  # it may have gone through, so the automation must not try as well
            raise
        except Exception:
            store.give_back(taken)
            raise
        return {**out, "taken": len(taken)}

    @call
    def test_cancel(self, order_id):
        paper.cancel(int(order_id))

    @call
    def test_exits(self, symbol, stop, target, why=None, trail=None, closing=None):
        """Move the exits of a TEST position, and its holding period when `why` names one."""
        item, why = self._item(symbol), holding.clean(why)
        q = feeds.quotes([item]).get(symbol) if why and item["kind"] in ("equity", "etf") else None
        paper.set_exits(symbol, _price(stop), _price(target), why, q.price if q else None, trail if isinstance(trail, bool) else None, closing if isinstance(closing, bool) else None)

    @call
    def test_switch(self, symbol, what, on):
        """Turn one kind of stop on or off for one TEST position."""
        if guard.power_on():
            raise ValueError("You are in POWER mode")
        if what not in ("trail", "closing") or not isinstance(on, bool):
            raise ValueError("Unknown switch")
        paper.switch(_symbol(symbol), what, on)

    @call
    def test_convert(self, symbol):
        """Keep a same-day TEST buy as a delivery holding."""
        if guard.power_on():
            raise ValueError("You are in POWER mode")
        paper.convert(_symbol(symbol), universe.swings(symbol))

    @call
    def reanalyze(self, symbol=""):
        """Check one holding, or all of them, from today's prices. The answer comes through `review`."""
        only, mode = _symbol(symbol) if symbol else "", self._mode()
        if guard.power_on():
            acct, plans, owned = self._live_account(force=True), {r["symbol"]: r for r in db.rows("SELECT * FROM live_plans")}, self._owned()
            held = [{**h, "stop": owned.get(h["symbol"], {}).get("stop"), "target": owned.get(h["symbol"], {}).get("target"),
                     "plan": holding.describe(plans[h["symbol"]]["body"], plans[h["symbol"]]["at"]) if h["symbol"] in plans else None}
                    for h in [*acct["holdings"], *acct["positions"]]]
        else:
            held = paper.summary(self._lookup)["positions"]
        held = [{**{k: h.get(k) for k in ("symbol", "avg", "qty", "stop", "target", "plan", "product", "hit", "line")}, "kind": (self._lookup(h["symbol"]) or {}).get("kind", "")}
                for h in held if not only or h["symbol"] == only]
        if not held:
            raise ValueError("You do not hold that" if only else "Nothing held yet")
        return scanner.job.start("review", lambda: scanner.reanalyze(held, mode))

    @call
    def review(self):
        """The newest answer, with the mood of the market's own headlines beside it."""
        if not scanner.last_review:
            return None
        mood = news.market()
        return {**scanner.last_review, "until": reviews.until(scanner.last_review["at"]).timestamp(), "market": {"word": mood["word"], "count": mood["count"]}}

    @call
    def test_reset(self, phrase):
        if phrase != "RESET":
            raise ValueError("Type RESET to clear the TEST account")
        paper.reset()
        store.drop("test", "The TEST account was reset")
        reviews.forget("test")

    # ---------- the scorecard, which only keeps score ----------

    @call
    def scorecard(self):
        return scorecard.view()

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

    # ---------- the live bot, which only shows signals ----------

    @call
    def bot(self):
        return bot.view()

    @call
    def bot_votes(self, symbol):
        return bot.strategies(_symbol(symbol))

    @call
    def bot_add(self, what):
        """`what` is a list of symbols, "mine" for the portfolio or "buys" for the strongest of the newest analysis."""
        if what == "mine":
            names = [s for s in self._owned() if scanner._home(s)]
        elif what == "buys":
            names = [r["symbol"] for r in scanner.current.rows if r.get("top") and r["kind"] in ("equity", "etf")]
        elif isinstance(what, list) and 0 < len(what) <= bot.MOST:
            names = [self._item(s)["symbol"] for s in what]
        else:
            raise ValueError("Choose a share to add")
        if not names:
            raise ValueError("There are no shares in your portfolio" if what == "mine" else "The newest analysis has no BUY. Analyse a section first")
        return bot.add(names)

    @call
    def bot_remove(self, symbol):
        bot.remove(_symbol(symbol))

    # ---------- the automation and the bell ----------

    @call
    def bell(self):
        return {"rows": store.bell(), "plans": store.plans(None, "waiting"), "unseen": store.unseen()}

    @call
    def bell_seen(self):
        store.seen()

    @call
    def automation(self):
        now = clock.now()
        day = market_days.next_session(now)
        today = now.date().isoformat() if market_days.is_session(now.date()) else None
        shown = [s for s in dict.fromkeys([today, day.isoformat()]) if s]
        return {"on": config.get("auto_on"), "mode": config.get("auto_mode"), "until": proposals.until(), "doing": runner.doing(now), "least": proposals.LEAST_CASH, "next": day.isoformat(), "today": today,
                "days": [{"session": s, "runs": {k: store.run(s, k) for k in ("research", "plans:test", "plans:power", "report")}, "plans": store.plans(s)} for s in shown],
                "past": [r for r in store.runs(60) if r["session"] not in shown and r["stage"] in ("research", "report")][:20],
                "real": {"allowed": execution.allowed(), "why": execution.real_problem(), "power": guard.power_on(), "can": self._allow_power},
                "startup": {"can": desktop.can_start_with_windows(), "on": desktop.starts_with_windows()}}

    @call
    def automation_sections(self):
        """Each section with how many there are now, for the boxes in Settings."""
        return research.sections()

    @call
    def automation_day(self, session):
        """An earlier trading day, for looking back."""
        session = datetime.strptime(str(session)[:10], "%Y-%m-%d").date().isoformat()
        return {"session": session, "runs": {k: store.run(session, k) for k in ("research", "plans:test", "plans:power", "report")}, "plans": store.plans(session)}

    @call
    def automation_accounts(self):
        """The cash in each account, for choosing where the automation works."""
        out = {"least": proposals.LEAST_CASH, "test": {"cash": paper.available()}}
        try:
            out["power"] = {"cash": kite.funds()["available"]} if kite.connected() else {"error": "Zerodha is not signed in"}
        except KNOWN as exc:
            out["power"] = {"error": str(exc)}
        return out

    @call
    def automation_set(self, on, mode=None):
        if on is not True:
            execution.allow(False)
            config.update({"auto_on": False})
            store.note("automation off")
            return
        if mode not in proposals.MODES:
            raise ValueError("Choose TEST, POWER or both")
        if edition.TEST_ONLY and mode != "test":
            raise ValueError(edition.WHY)
        config.update({"auto_on": True, "auto_mode": mode})
        store.note("automation on", mode=mode)

    @call
    def automation_decide(self, plan_id, version, yes):
        """Approve or reject one trade. Only the version you were shown can be approved."""
        if isinstance(version, bool) or not isinstance(version, (int, float)):
            raise ValueError("Unknown trade")
        return store.approve(str(plan_id), int(version)) if yes is True else store.reject(str(plan_id))

    @call
    def automation_real(self, on):
        """The switch that lets approved real trades be sent. Off after every start."""
        if on and not self._allow_power:
            raise ValueError("Real trading only works in the desktop app")
        execution.allow(on is True)

    @call
    def automation_run(self, stage):
        """Start one stage by hand. The rules stay the same."""
        now = clock.now()
        if stage == "research":
            return runner.start_research(runner.session_for(now, True))
        if stage == "check":
            if not config.get("auto_on"):
                raise ValueError("Switch the automation on first")
            if not store.plans(now.date().isoformat(), "approved"):
                raise ValueError("There are no approved trades for today")
            start, end = config.get("auto_enter"), proposals.until()
            if not market_days.at(now.date(), start) <= now < market_days.at(now.date(), end):
                raise ValueError(f"Trades are only sent between {start} and {end}. You can change this in Settings")
            execution.pass_over(self._lookup, runner.tell, now)
            return
        if stage == "report":
            if not market_days.is_session(now.date()):
                raise ValueError("NSE is closed today")
            return runner.make_report(now.date().isoformat())
        raise ValueError("Unknown stage")

    @call
    def automation_history(self, plan_id):
        return store.history(str(plan_id))

    @call
    def start_with_windows(self, on):
        desktop.start_with_windows(on is True)

    # ---------- POWER account ----------

    @call
    def power(self, on, phrase=""):
        if on and not self._allow_power:
            raise ValueError("Real trading only works in the desktop app")
        guard.set_power(on is True, str(phrase))
        self._forget_account()

    @call
    def halt(self):
        return guard.halt()

    @call
    def prepare_order(self, symbol, side, qty, kind, limit, product, stop, target, why=None, short=False):
        item = self._item(symbol)
        q = feeds.quotes([item], 0).get(symbol)
        return guard.prepare(item, side, qty, kind, _price(limit), product, _price(stop), _price(target), q, holding.clean(why), short is True)

    @call
    def prepare_exits(self, symbol, stop, target, why=None):
        item = self._item(symbol)
        return guard.prepare_exits(item, _price(stop), _price(target), feeds.quotes([item], 0).get(symbol), holding.clean(why))

    @call
    def confirm_order(self, ticket):
        o = guard.ticket(str(ticket))
        if o and not o.get("exits") and not o.get("cover"):
            out = self._by_hand("power", o["symbol"], o["side"], bool(o["short"]), lambda: guard.confirm(str(ticket)))
        else:
            out = guard.confirm(str(ticket))
        self._live_at = 0
        return out

    @call
    def dismiss_alarm(self, key):
        guard.dismiss(str(key))

    @call
    def cancel_live(self, order_id):
        guard.cancel(str(order_id))
        self._live_at = 0

    # ---------- settings ----------

    @call
    def save_settings(self, changes):
        if not isinstance(changes, dict) or len(changes) > 40:
            raise ValueError("Nothing to save")
        if edition.TEST_ONLY and (changes.get("feed") == "kite" or changes.get("ai_provider", "ollama") != "ollama" or changes.get("auto_mode", "test") != "test"):
            raise ValueError(edition.WHY)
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
        before = config.get("mood")
        out = config.update(changes)
        if out["mood"] != before:
            runner.mood_changed()
            scorecard.switched()
        if "feed" in changes:
            feeds.reset()
        if "kite_plan" in changes:
            self._forget_account()
        return out

    @call
    def save_key(self, name, value):
        value = str(value).strip()
        if edition.TEST_ONLY and name not in edition.KEYS:
            raise ValueError(f"{edition.WHY}, so it keeps no other key than the Upstox token")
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
        elif name.removesuffix("_api_key") in brain.CLOUD:
            who = name.removesuffix("_api_key")
            found = brain.cloud_models(who, value)  # also proves the key works
            vault.put(name, value)
            if found and config.get(f"ai_model_{who}") not in found:
                config.update({f"ai_model_{who}": found[0]})
            return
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
        elif str(name).removesuffix("_api_key") in brain.CLOUD:
            gone = vault.drop(name)
            if config.get("ai_provider") == name.removesuffix("_api_key"):
                config.update({"ai_provider": "ollama"})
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
        self._forget_account()

    @call
    def kite_login(self, plan):
        if edition.TEST_ONLY:
            raise ValueError(edition.WHY)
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
                 "kite_apps": "https://developers.kite.trade/apps", "kite": "https://kite.zerodha.com/", "coin": "https://coin.zerodha.com/", "ollama": "https://ollama.com/download",
                 **{f"{who}_keys": c["keys"] for who, c in brain.CLOUD.items()}}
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
        if self._web:  # the browser to open it in is the one on the other computer
            return url
        webbrowser.open(url)

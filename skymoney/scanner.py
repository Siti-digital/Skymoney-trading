"""Runs a section scan end to end and keeps the result in memory for the screen."""

from __future__ import annotations

import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

from . import backtest, brain, clock, config, daytest, db, reviews, scorecard
from .analysis import ensemble, fundamentals, income, locks, plan, ranges, trend, value
from .broker.costs import round_trip
from .data import bars, feeds, funds, news, past, prices, universe, watch

log = logging.getLogger("skymoney")

TYPICAL_TRADE = 50_000.0
FORMER_AGE = 30 * 86400.0  # companies that left a group only teach the strategies, so month-old prices will do
BIG_MOVE = 5.0  # %, a move today that the votes, made from closing prices, cannot know about
WHOLE = {"large": 100, "mid": 150, "small": 250}  # companies a section learns from, as in the diary's tests
LESSON_AGE = 7 * 86400.0
TOP = backtest.Rules.max_positions  # BUYs marked as the strongest in a section
NIFTY_FUND = "NIFTYBEES"  # keeps its dividends, so its price shows what an index investor really earned


class Scan:
    """One finished scan. Everything the detail view needs is already computed."""

    def __init__(self):
        self.segment, self.rows, self.items, self.panel, self.signals, self.calib = "", [], {}, None, None, None
        self.health: dict[str, dict] = {}
        self.news: dict[str, list] = {}
        self.trend: dict[str, dict] = {}  # how steadily each share falls, and whether it is erratic
        self.locks: dict[str, dict] = {}  # shares that stood at a daily limit in the last few days
        self.moves: dict = {}  # what the day after a steady fall usually did in this group
        self.plans: dict[str, dict] = {}  # every holding period of the shares opened so far
        self.lesson: dict | None = None  # what a whole section taught the strategies, when this is only a few shares
        self.view = ranges.LONG  # the range whose candles the strategies read
        self.bars: prices.Panel | None = None  # those candles, when they are shorter than a day. `panel` is always daily
        self.mine: list[str] = []  # the live bot: which of these shares were asked for
        self.at = 0.0


class Stopped(Exception):
    """The user pressed Stop."""


class Job:
    """A single background task with progress the screen can poll."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "kind": "", "text": "", "done": 0, "total": 0, "error": "", "stopped": False, "id": 0}
        self.stopping = False

    def start(self, kind: str, work) -> int:
        with self.lock:
            if self.state["running"]:
                raise RuntimeError("Something is already running. Let it finish first")
            self.state = {"running": True, "kind": kind, "text": "Starting", "done": 0, "total": 0, "error": "", "stopped": False, "id": self.state["id"] + 1}
            self.stopping = False

        def body():
            error, stopped = "", False
            try:
                work()
            except Stopped:
                stopped = True
            except Exception as exc:
                import logging
                logging.getLogger("skymoney").exception("%s failed", kind)
                error = str(exc)[:300] or type(exc).__name__
            with self.lock:
                self.state.update(running=False, error=error, stopped=stopped, text="")
        threading.Thread(target=body, daemon=True).start()
        return self.state["id"]

    def stop(self) -> None:
        self.stopping = True

    def say(self, text: str):
        if self.stopping:
            raise Stopped
        with self.lock:
            self.state.update(text=text, done=0, total=0)

    def tick(self, done: int, total: int):
        if self.stopping:
            raise Stopped
        with self.lock:
            self.state.update(done=done, total=total)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)


job = Job()
current = Scan()
last_backtest: dict = {}
last_fetch: dict = {}
last_review: dict = {}  # the newest Reanalyze of the portfolio
notes: dict[str, dict] = {}  # AI answers by symbol
beside: dict[str, tuple[dict, Scan]] = {}  # the Top performers analysed last: each row, and the scan it came from
board: dict = {"at": 0.0, "missed": []}  # when that was, and which shares no section could judge
board_notes: dict[str, dict] = {}  # AI answers about those
ranged: dict[tuple[str, str], tuple[dict, Scan]] = {}  # single shares analysed again on another range
ranged_notes: dict[tuple[str, str], dict] = {}
ranged_last: dict = {"at": 0.0, "symbol": "", "view": ""}  # the newest of them


def mood() -> str:
    """The range the whole engine works on now, chosen in Settings."""
    return ranges.MOODS[config.get("mood")]


def cost_of(kind: str, product="CNC") -> float:
    return round_trip(kind, product, TYPICAL_TRADE, config.get("slippage_bps"))


def _live_price(item, quotes, frame):
    q = quotes.get(item["symbol"])
    last = float(frame["close"].iloc[-1])
    if q and q.ts > pd.Timestamp(frame.index[-1]).tz_localize(clock.IST).timestamp() and 0.6 < q.price / last < 1.6:
        return q.price, 100 * (q.price / q.prev_close - 1) if q.prev_close else 0.0
    prev = float(frame["close"].iloc[-2]) if len(frame) > 1 else last
    return last, 100 * (last / prev - 1)


def fetch_market() -> None:
    job.say("Downloading the latest lists from NSE and AMFI")
    report = universe.refresh(job.tick)
    last_fetch.clear()
    last_fetch.update(report)


def scan(segment: str, count: int, sector: str, owned: dict[str, dict], symbol: str = "", view: str = ranges.LONG) -> None:
    """Analyse the top `count` of a section, or one `symbol` among its neighbours, and show it."""
    s = build(segment, count, sector, owned, symbol, view)
    global current
    current = s
    notes.clear()
    _forget_ranged(set(s.items))


def _forget_ranged(symbols: set[str]) -> None:
    """A new analysis makes the older ones of the same shares out of date."""
    for kept in (ranged, ranged_notes):
        for k in [k for k in list(kept) if k[0] in symbols]:
            kept.pop(k, None)


def analyse_range(symbol: str, view: str, owned: dict[str, dict], near: int = 30) -> None:
    """One share judged again among its neighbours, on the candles of another range. It is
    kept beside the section on screen and replaces nothing there."""
    home = next((s.segment for r, s in (beside.get(symbol) or (None, None), (find_row(symbol), current)) if r), None) or _home(symbol)
    if not home or home in ("mf", "bond"):
        raise RuntimeError("Only shares and ETFs can be analysed on other ranges")
    s = Scan()
    s.segment, s.view = home, view
    s.items = {i["symbol"]: i for i in universe.around(home, symbol, near)}
    if symbol not in s.items:
        raise RuntimeError("This share is no longer in its section. Press Fetch market and try again")
    _scan_market(list(s.items.values()), s, owned, 0, "", True, {symbol})
    s.at = time.time()
    if not s.rows:
        raise RuntimeError("No prices arrived for this share. Try again in a moment")
    ranged_notes.pop((symbol, view), None)
    ranged[symbol, view] = s.rows[0], s
    while len(ranged) > 40:
        ranged.pop(next(iter(ranged)))
    ranged_last.update(at=s.at, symbol=symbol, view=view)


def build(segment: str, count: int, sector: str, owned: dict[str, dict], symbol: str = "", view: str = ranges.LONG) -> Scan:
    """The same analysis, without changing what is on the screen."""
    job.say("Choosing the companies" if segment != "mf" else "Ranking funds against their categories")
    items = universe.around(segment, symbol) if symbol else universe.pick(segment, count, sector)[0]
    if not items:
        raise RuntimeError("Nothing matches that filter")
    s = Scan()
    s.segment, s.view = segment, view if segment not in ("mf", "bond") else ranges.LONG
    s.items = {i["symbol"]: i for i in items}
    if segment == "mf":
        s.rows = _scan_funds(items, owned)
    elif segment == "bond":
        s.rows = _scan_bonds(items, s, owned)
    else:
        _scan_market(items, s, owned, count, sector, bool(symbol))
    s.at = time.time()
    return s


def build_part(segment: str, crowd: list[dict], only: set[str], view: str) -> Scan:
    """A part of a section for the automation. Just `only` are judged, among `crowd`, with
    everything the usual group taught the strategies."""
    s = Scan()
    s.segment, s.view, s.items = segment, view, {i["symbol"]: i for i in crowd}
    s.lesson = teacher(segment, view)
    _scan_market(crowd, s, {}, 0, "", True, only)
    s.at = time.time()
    return s


def scan_movers(symbols: list[str], owned: dict[str, dict], view: str = ranges.LONG) -> None:
    """Analyse only the shares in Top performers. Votes compare shares with each other, and
    big movers alone would be a strange crowd to compare with, so each is judged among the
    companies nearest it in size. The strategies' track records come from its whole section."""
    job.say("Finding where each share belongs")
    homes: dict[str, list[str]] = {}
    for symbol in dict.fromkeys(symbols):
        if home := _home(symbol):
            homes.setdefault(home, []).append(symbol)
    if not homes:
        raise RuntimeError("None of these shares belongs to a section the engine can judge")
    found: dict[str, tuple[dict, Scan]] = {}
    for seg, mine in homes.items():
        near = max(8, min(30, 240 // len(mine)))  # many shares bring many neighbours, so fewer each will do
        items = list({i["symbol"]: i for symbol in mine for i in universe.around(seg, symbol, near)}.values())
        s = Scan()
        s.segment, s.view, s.items = seg, view, {i["symbol"]: i for i in items}
        _scan_market(items, s, owned, 0, "", True, set(mine))
        s.at = time.time()
        found |= {r["symbol"]: (r, s) for r in s.rows}
    beside.clear()
    beside.update(found)
    board_notes.clear()
    _forget_ranged(set(found))
    board.update(at=time.time(), missed=[x for x in dict.fromkeys(symbols) if x not in found])


def verdicts() -> dict[str, tuple[str, str]]:
    """{symbol: (the newest verdict, where it came from)}: "board" for Top performers, "section" for a section."""
    out = {r["symbol"]: (r["action"], "section") for r in current.rows}
    return out | {k: (r["action"], "board") for k, (r, s) in beside.items() if k not in out or s.at > current.at}


def _past_groups(segment: str, count: int, sector: str) -> list | None:
    """The companies this scan would have looked at in each half-year of the past five years."""
    if segment not in universe.SIZE:
        return None
    tags = {i["symbol"]: i["sector"] for s in universe.SIZE for i in universe.members(s)} if sector else {}
    return past.current(past.groups(segment, count, tags, sector), clock.now().date() - timedelta(days=5 * 366))


def _load_group(symbols: list[str], parts: list | None, say=None, tick=None) -> prices.Panel:
    """Prices for a scan. Today's list is mostly past winners, and votes that learned from
    it alone would look better than they are. So the strategies learn from the companies
    that were in the group at the time, and only today's list is judged today."""
    say, tick, extra = say or job.say, tick or job.tick, {}
    if parts:
        former = [s for s in dict.fromkeys(s for _, found in parts for s in found) if s not in set(symbols)]
        gone = past.left_prices(former)
        say("Loading companies that used to be in this group")
        old = prices.load([s for s in former if s not in gone], progress=tick, age=FORMER_AGE)
        extra = {s: prices._join_events(f) for s, f in old.items()} | gone
    say("Loading 5 years of prices")
    p = prices.load_panel(symbols, progress=tick, extra=extra)
    if parts:
        p.member = past.table(parts, p.close.index, p.close.columns)
        p.member.iloc[-1] = p.close.columns.isin(symbols)
    return p


TEACHERS = {"penny": "small", "new": "small"}  # sections too young or too odd to learn from teach nothing themselves
ETF_CLASS = 150  # ETFs by trading that teach the strategies about ETFs


def teacher(segment: str, view: str = ranges.LONG) -> dict | None:
    """The lesson the automation uses for any section, so that analysing more shares never
    changes what the votes of a share are worth."""
    if segment == "etf":
        return lesson("etf", view=view, size=ETF_CLASS)
    return lesson(TEACHERS.get(segment, segment), view=view)


def lesson(segment: str, say=None, tick=None, view: str = ranges.LONG, size: int = 0) -> dict | None:
    """What five years of a whole section taught the strategies: their track records, and
    what followed each score. A few shares alone would teach them mostly noise, and today's
    list alone mostly the past of winners. Worked out once a week. Every range has lessons
    of its own. Those from short candles come from today's list, over weeks to three years."""
    size = size or WHOLE.get(segment, 0)
    if not size:
        return None
    found = db.cache_get(_lesson_key(segment, view), LESSON_AGE)
    if found is None:
        try:
            items = universe.pick(segment, size)[0]
            r = ranges.RANGES[view]
            if r.minutes:
                (say or job.say)(f"Learning from {r.candle} of the whole section, once a week")
                p = bars.panel(items, r.minutes, r.per_day, tick or job.tick)
            else:
                p = _load_group([i["symbol"] for i in items], _past_groups(segment, size, ""), say, tick)
                (say or job.say)("Learning from the whole section, once a week")
            found = _keep_lesson(segment, p, ensemble.build(p, ahead=r.ahead), view)
        except Stopped:
            raise
        except Exception as exc:  # better to learn from a few shares than not to answer
            log.warning("Learning from %s: %s", segment, type(exc).__name__)
    return found


def _lesson_key(segment: str, view: str) -> str:
    return f"lessons:{segment}" + ("" if view == ranges.LONG else f":{view}")


def _keep_lesson(segment: str, p: prices.Panel, sig, view: str = ranges.LONG) -> dict:
    out = {"record": sig.tstat, "calib": ensemble.calibrate(p, sig, cost_of("equity"), ahead=ranges.RANGES[view].ahead).pack()}
    db.cache_put(_lesson_key(segment, view), out)
    return out


def _scan_market(items, s: Scan, owned, count: int, sector: str, alone: bool, only: set[str] | None = None) -> None:
    """`alone`: these few are not a whole section. `only`: judge just these, the rest is their company."""
    r = ranges.RANGES[s.view]
    s.lesson = s.lesson or (lesson(s.segment, view=s.view) if alone else None)
    # Short candles teach the votes themselves, so the daily prices need only today's list.
    s.panel = _load_group([i["symbol"] for i in items], None if alone or r.minutes else _past_groups(s.segment, count, sector))
    items = [i for i in items if i["symbol"] in s.panel.close.columns and pd.notna(s.panel.close[i["symbol"]].iloc[-1]) and (not only or i["symbol"] in only)]
    if not items:
        if only:
            return
        raise RuntimeError("No prices arrived for these companies. Try again in a moment")
    if s.segment != "etf":
        job.say("Reading company accounts")
        s.health = fundamentals.assess_many(items, job.tick)
        value.forget()
        learned = {}
        for i in items:  # NSE leaves many new and tiny companies unclassified
            if i["sector"] == "Unclassified" and s.health[i["symbol"]].get("sector"):
                learned[i["symbol"]] = s.health[i["symbol"]]["sector"]
                i["sector"] = universe.YAHOO_SECTORS.get(learned[i["symbol"]], learned[i["symbol"]])
        universe.learn_sectors(learned)
        job.say("Reading recent news")
        s.news = news.for_many(items)
    if r.minutes:
        _load_bars(s)
    job.say(f"Running 20 strategies on {r.candle}")
    _signals(s, items[0]["kind"])
    if not alone and not sector and count == WHOLE.get(s.segment):
        _keep_lesson(s.segment, s.bars or s.panel, s.signals, s.view)
    # Free delayed prices arrive one stock at a time, too slowly for huge scans.
    quotes = feeds.quotes(items) if feeds.active().realtime or (clock.is_session_time() and len(items) <= 300) else {}
    navs = funds.nav_by_isin() if s.segment == "etf" else {}
    job.say("Working out targets and stops")
    with ThreadPoolExecutor(3) as pool:  # each share's futures are worked out on their own
        for n, row in enumerate(pool.map(lambda i: _row(s, i, quotes, navs, owned.get(i["symbol"])), items)):
            s.rows.append(row)
            job.tick(n + 1, len(items))
    s.rows.sort(key=lambda r: (-r["buy"], -r["strength"]))
    if not alone:
        _mark_strongest(s.rows)
        try:
            scorecard.record(s.segment, s.rows, s.panel, cost_of("equity") if s.view == ranges.LONG else cost_of("equity", "MIS"), s.view)
            if s.view == "1D":
                scorecard.record("short", strongest_shorts(s.rows), s.panel, cost_of("equity", "MIS"), s.view)
        except Exception as exc:  # keeping score must never cost the user an analysis
            log.warning("Scorecard: %s", type(exc).__name__)


def _mark_strongest(rows: list[dict]) -> None:
    """Number the BUYs with the most votes, up to as many as the backtest holds at once.
    It fills its places in this order, so its results say nothing about the BUYs after them."""
    for n, r in enumerate([r for r in rows if r["action"] == "BUY"][:TOP], 1):
        r["top"] = n


def strongest_shorts(rows: list[dict]) -> list[dict]:
    """The same for short sales, in a copy, so that nobody takes them for Buys."""
    found = sorted((r for r in rows if r["action"] == "SELL" and r.get("short") and r["price"] >= config.SPEC["penny_price"][0]), key=lambda r: (-r["sell"], r["strength"]))
    return [{**r, "plan": r["short"], "top": n} for n, r in enumerate(found[:TOP], 1)]


def _load_bars(s: Scan) -> None:
    r = ranges.RANGES[s.view]
    job.say(f"Loading {r.candle}")
    s.bars = bars.panel([s.items[x] for x in s.panel.close.columns if x in s.items], r.minutes, r.per_day, job.tick)
    if bars.age(s.bars) > 7:
        raise RuntimeError(f"The newest {r.candle} are more than a week old. Check your internet connection and try again")


def _signals(s: Scan, kind: str) -> None:
    p, ahead = s.bars or s.panel, ranges.RANGES[s.view].ahead
    if s.lesson:
        s.signals, s.calib = ensemble.build(p, s.lesson["record"], ahead), ensemble.Calibration.unpack(s.lesson["calib"])
    else:
        s.signals = ensemble.build(p, ahead=ahead)
        s.calib = ensemble.calibrate(p, s.signals, cost_of(kind), ahead=ahead)
    c = s.panel.close
    fall, wild, line, flips = (x.iloc[-1] for x in (trend.falling(c), trend.erratic(c), trend.straightness(c, 20), trend.crossings(c)))
    s.trend = {k: {"falling": bool(fall[k]), "erratic": bool(wild[k]), "line": None if pd.isna(line[k]) else round(float(line[k]), 2), "flips": 0 if pd.isna(flips[k]) else int(flips[k])}
               for k in c.columns}
    s.locks = s.locks or locks.recent(s.panel, {k: watch.band(k) for k in c.columns})
    s.moves = trend.day_moves(s.panel.open, c)


def _style(s: Scan, item: dict, health: dict, atr_pct: float, turnover: float) -> tuple[str, str]:
    if s.segment == "etf":
        return "swing", "ETF: spread across many companies, suited to swings of a few weeks or longer"
    return plan.choose_style(health["verdict"], atr_pct, turnover, item["series"])


def usual_hold(segment: str, style: str = "positional") -> str | None:
    """The exact period a section normally holds for. Weak and unknown companies keep their
    short trades, and sections that were not tested get a period for each share."""
    chosen = config.get(f"hold_{segment}") if segment in universe.SIZE and style == "positional" else "best"
    return None if chosen == "best" else chosen


def about(s: Scan) -> dict:
    """Which candles the votes come from, for the screen."""
    r = ranges.RANGES[s.view]
    return {"key": s.view, "label": r.label, "next": r.next, "candle": r.candle, "days": r.days, "to": bars.until(s.bars, r.minutes) if s.bars else None}


def _lead(s: Scan, symbol: str) -> float:
    """How far shares with this score beat the average one, per HORIZON days, as plans expect it."""
    r, lead = ranges.RANGES[s.view], s.calib.lookup(_score(s, symbol))["lead"]
    return lead if r.key == ranges.LONG else lead * ensemble.HORIZON / r.days


def _score(s: Scan, symbol: str) -> float:
    x = float(s.signals.composite[symbol].iloc[-1])
    return 0.0 if math.isnan(x) else x


def _row(s: Scan, item: dict, quotes, navs, own) -> dict:
    symbol, view, long = item["symbol"], ranges.RANGES[s.view], s.view == ranges.LONG
    f = s.panel.frame(symbol)
    price, day = _live_price(item, quotes, f)
    turnover = float((f["close"] * f["volume"]).iloc[-20:].mean())
    unit = plan.atr_last(f)
    health = s.health.get(symbol) or {"verdict": "Fund", "score": None, "flags": []}
    past, lead = s.calib.lookup(_score(s, symbol)), _lead(s, symbol)
    style, why = _style(s, item, health, 100 * unit / price, turnover) if long else (view.style, f"Most strategies vote buy on {view.candle}. This speaks for the next {view.next} only")
    usual = usual_hold(s.segment, style) if long else view.key
    if usual and long:
        why += f". {plan.EVERY[usual].label.capitalize()} is the usual hold for {universe.SEGMENTS[s.segment].lower()}s"
    zones = plan.levels(f, price)
    bull, bear, hold = (float(x[symbol].iloc[-1]) for x in (s.signals.bull, s.signals.bear, s.signals.hold))
    warnings = list(health["flags"][:3])
    premium = None
    if s.segment == "etf" and navs.get(item["isin"]):
        premium = 100 * (item["close"] / navs[item["isin"]] - 1)
        if abs(premium) > 1:
            warnings.append(f"Trades {abs(premium):.1f}% {'above' if premium > 0 else 'below'} the value of what it holds")
            # Funds drift back to what they hold, as ETF arbitrage desks ensure.
            shift = min(0.25, abs(premium) / 20)
            bull, bear = (bull, bear + shift) if premium > 0 else (bull + shift, bear)
    if len(f) < 120:
        warnings.append(f"Only {len(f)} days of trading history: signals are weak evidence")
    if not long and math.isnan(bull):
        warnings.append(f"No recent {view.candle} for it, so the strategies could not vote")
    if item["series"] == "BE":
        warnings.append("Trade-to-trade stock: intraday is not allowed")
    if long and f.index[-1].date() < clock.now().date() and abs(moved := 100 * (price / float(f["close"].iloc[-1]) - 1)) >= BIG_MOVE:
        warnings.append(f"It {'rose' if moved > 0 else 'fell'} {abs(moved):.0f}% after the last closing price the votes know. Analyse it again once that day's close is out, by about 7 pm")
    if turnover < 2e7:
        warnings.append("Thin trading: large orders will move the price")
    buy, sell = ensemble.split_votes(bull, bear)
    mood = news.lean(s.news.get(symbol, []))
    mood["shift"] = max(-5, min(5, round(8 * mood["score"])))  # never more than five points: old news cannot be tested
    buy = max(1, min(99, buy + mood["shift"]))
    sell, strength = 100 - buy, 50.0 if math.isnan(bull) or math.isnan(bear) else 100 * ensemble.buy_share(bull, bear) + mood["shift"]
    if mood["word"] == "Bad":
        warnings.append("Recent headlines about it are mostly bad")
    lean = buy  # the same for a share you own: what the live bot goes by, and the speedometer shows
    keys = [style]
    if not long:
        keys = [k for k in dict.fromkeys((style, view.key)) if k != "intraday" or item["series"] == "EQ"]
    elif buy >= 50 or own:  # the exact period matters only for something worth buying or already held
        keys += [k for k in plan.FAMILY[style] if k != "5Y"]
    plans = plan.make_all(f, symbol, price, lead, cost_of(item["kind"]), zones, config.get("futures"), keys, cost_of(item["kind"], "MIS"))
    made, period = plans.get(style), plan.best_period(plans, style, usual) if len(keys) > 1 or not long else None
    if s.view == "1D" and "intraday" in plans:  # out by 3:15 pm. "1 day" would keep the share overnight
        period = "intraday"
    path = s.trend.get(symbol, {})
    q, seen = quotes.get(symbol), watch.of(symbol, item["series"])
    lock = locks.about(s.locks.get(symbol), locks.now(q, seen["band"]) if q and clock.day_of(q.ts) >= f.index[-1].date() else None)
    if lock["why"]:
        warnings.insert(0, lock["why"])
    elif lock["quiet"]:
        warnings.append(f"Hardly trades: on {lock['quiet']} of the last {locks.AFTER + 1} days it had one single price all day")
    if seen["lists"]:
        warnings.insert(0, watch.words(seen))
    elif seen["problem"]:
        warnings.append(seen["problem"])
    short = None
    may = _shortable(item, turnover) and not lock["why"] and seen["same_day"]
    if s.view == "1D" and sell >= config.get("min_buy_pct") and not own and may:
        short = plan.make_short(f, symbol, price, s.calib.lookup(_score(s, symbol))["lead"], cost_of(item["kind"], "MIS"), zones, config.get("futures"))
    if long and path.get("falling") and sell > buy and not own and may:
        short = plan.make_short(f, symbol, price, s.moves["mean"], cost_of(item["kind"], "MIS"), zones, config.get("futures"))
    row = {"symbol": symbol, "name": item["name"], "sector": item["sector"], "kind": item["kind"], "price": round(price, 2), "day": round(day, 2),
           "mcap": item.get("mcap", 0), "turnover": turnover, "atr_pct": round(100 * unit / price, 2), "health": health["verdict"], "health_score": health["score"],
           "buy": buy, "sell": sell, "hold": None, "lean": lean, "strength": round(strength, 2), "top": None, "hit": round(100 * past["hit"], 1), "base": round(100 * past["base"], 1), "style": style, "style_why": why, "usual": usual,
           "plan": made, "period": period, "exact": plans.get(period), "short": short, "trend": path, "lock": lock, "same_day": seen["same_day"], "news": mood, "moves": s.moves if short else None, "warnings": warnings, "premium": None if premium is None else round(premium, 2), "owned": bool(own), "bars": len(f),
           "view": s.view, "listed": item.get("listed", ""), "spark": [round(float(x), 2) for x in f["close"].iloc[-60:]]}
    if own:
        advice = plan.manage(f, price, own["avg"], own["qty"], own.get("stop"), None if own.get("hit") else own.get("target"), zones, own.get("weight", 0), config.get("max_position_pct"), own.get("line"))
        shift = mood["shift"] / 100
        row["buy"], row["hold"], row["sell"] = ensemble.three_way(max(0, bull + shift), max(0, bear - shift), hold, advice["extra_sell"], advice["extra_hold"])
        if row["sell"] > max(row["buy"], row["hold"]):
            advice["sell_part"], advice["sell_qty"] = 1.0, int(own["qty"])
        row["advice"] = {**advice, "qty": own["qty"], "avg": own["avg"], "product": own.get("product")}
    row["action"], row["action_why"] = _held_back(row, *_action(row))
    offer = row["exact"] or row["plan"]
    if s.view == "1D":
        offer = row["plan"] or row["exact"]  # out by 3:15 pm is what this range is about
    if not long and row["action"] == "BUY" and offer and offer["ev_pct"] <= 0:
        warnings.append(f"After costs, a trade like this is expected to end at {offer['ev_pct']:+.2f}% on average. The votes point up, but costs are larger than the move they usually bring")
    return row


def _action(r: dict) -> tuple[str, str]:
    """The headline word, with the reason it was chosen."""
    if r["owned"]:
        a = r["advice"]
        if r["sell"] > max(r["buy"], r["hold"]):
            return "SELL", a["notes"][0]
        if a["sell_part"] >= 1:
            return "SELL", a["notes"][0]
        if a["sell_qty"] > 0:
            return "PART SELL", a["notes"][0]
        return ("ADD", "Signals still favour buying") if r["buy"] >= max(r["hold"], r["sell"]) and r["buy"] >= 50 else ("HOLD", a["notes"][0])
    # A section's usual hold is the plan on offer, so it is the one that must pay.
    need, p = config.get("min_buy_pct"), r["usual"] and r["exact"] or r["plan"]
    if r["kind"] == "etf" and (r["sector"] == "Liquid" or r["atr_pct"] < 0.15):
        return "WATCH", "Cash-like fund: a place to park idle money, not a swing trade"
    if r.get("view", ranges.LONG) != ranges.LONG:
        return _short_action(r, need)
    path = r["trend"]
    if path.get("erratic"):
        return "AVOID", f"No pattern to trade: it crossed its own 20-day average {path['flips']} times in 60 days and ended about where it began"
    if r["health"] == "Weak" and r["turnover"] < 2e7:
        return "AVOID", "Weak company with thin trading: hard to get out of"
    if r["short"]:
        return "SELL", "Falling steadily, and more strategies vote sell than buy. Short sale for the same day only"
    if r["buy"] < 50:
        return "WATCH", "Falling steadily, but trades too thinly to sell short safely. Not one to buy" if path.get("falling") else "More strategies vote sell than buy, but it is not in a steady fall"
    if not p:
        return "WATCH", "No entry offers enough reward for its risk"
    if p["ev_pct"] <= 0:
        return "WATCH", "Votes are positive, but costs eat the expected gain"
    if r["buy"] < need:
        return "WATCH", f"Buy votes are below your {need}% bar"
    return "BUY", r["style_why"]


def _held_back(r: dict, word: str, why: str) -> tuple[str, str]:
    """No Buy for a share that could hardly be sold again, whatever the votes say."""
    if word not in ("BUY", "ADD"):
        return word, why
    if r["lock"]["why"]:
        return "HOLD" if word == "ADD" else "WATCH", r["lock"]["why"]
    if word == "BUY" and r["view"] == "1D" and not r["same_day"]:
        return "WATCH", "Votes say buy, but this share may not be bought and sold on the same day"
    return word, why


def _short_action(r: dict, need: int) -> tuple[str, str]:
    """On the shorter ranges the word follows the votes, as the owner asked, and says what
    they point to. Whether a trade pays after costs is shown beside it."""
    view = ranges.RANGES[r["view"]]
    if r["health"] == "Weak" and r["turnover"] < 2e7:
        return "AVOID", "Weak company with thin trading: hard to get out of"
    if r["sell"] >= need:
        return "SELL", f"{r['sell']}% of the votes on {view.candle} say sell for the next {view.next}. " + ("A short sale is possible, for the same day only" if r["short"] else "Not one to buy for that time, and a reason to sell if you hold it for that time")
    if r["buy"] < 50:
        return "WATCH", f"Votes on {view.candle} lean to sell, but below your {need}% bar"
    if r["buy"] < need:
        return "WATCH", f"Votes on {view.candle} lean to buy, but below your {need}% bar"
    if not (r["exact"] or r["plan"]):
        return "WATCH", "No entry offers enough reward for its risk"
    p = r["plan"] or r["exact"]
    return "BUY", r["style_why"] + (f". After costs, a trade like this is expected to end {p['ev_pct']:+.1f}%" if p.get("ev_pct", 0) <= 0 else "")


def _shortable(item: dict, turnover: float) -> bool:
    """Selling short needs an ordinary (EQ) listing and enough trading to buy back the same day."""
    return item["kind"] in ("equity", "etf") and item["series"] == "EQ" and turnover >= trend.SHORT_TURNOVER


def _scan_bonds(items, s: Scan, owned) -> list[dict]:
    job.say("Comparing yields")
    try:
        s.panel = prices.bond_panel([i["symbol"] for i in items])
    except RuntimeError:
        s.panel = None
    out, judged = [], income.judge_bonds(items)
    for i in items:
        j = judged[i["symbol"]]
        out.append(_income_row(i, j["buy"], owned.get(i["symbol"]), {"bond": j}, "Hold to maturity, or until it turns expensive", j["notes"]))
    return sorted(out, key=lambda r: -r["buy"])


def _scan_funds(items, owned) -> list[dict]:
    job.say("Loading fund histories")
    history = funds.histories([i["symbol"][2:] for i in items], job.tick)
    out = []
    for i in items:
        j = income.judge_fund(i, history[i["symbol"][2:]])
        if j:
            note = [f"Beats {j['rank']}% of its category", f"{j['cagr']}% a year over {j['years']} years, worst fall {j['fall']}%"]
            if j["good_years"] is not None:
                note.append(f"{j['good_years']}% of its one-year stretches beat a fixed deposit")
            out.append(_income_row(i, j["buy"], owned.get(i["symbol"]), {"fund": j}, "Years, ideally through a monthly SIP", note))
    return sorted(out, key=lambda r: -r["buy"])


def _income_row(i, buy, own, extra, why, notes_) -> dict:
    row = {"symbol": i["symbol"], "name": i["name"], "sector": i["sector"], "kind": i["kind"], "price": i["close"], "day": None, "mcap": 0,
           "turnover": i["turnover"], "atr_pct": None, "health": "", "health_score": None, "buy": buy, "sell": 100 - buy, "hold": None, "hit": None, "base": None,
           "style": "income", "style_why": why, "plan": None, "warnings": [], "premium": None, "owned": bool(own), "bars": 0, "listed": "", "spark": [],
           "notes": notes_, **extra}
    if own:
        lean = (buy - 50) / 50
        row["buy"], row["sell"] = round(max(0, lean) * 60), round(max(0, -lean) * 60)
        row["hold"] = 100 - row["buy"] - row["sell"]
        row["action"], row["action_why"] = ("SELL", notes_[0]) if row["sell"] > row["hold"] else ("HOLD", notes_[0])
    else:
        row["action"] = "BUY" if buy >= config.get("min_buy_pct") else "WATCH" if buy >= 45 else "AVOID"
        row["action_why"] = notes_[0]
    return row


def find_row(symbol: str) -> dict | None:
    return next((r for r in current.rows if r["symbol"] == symbol), None)


def _find(symbol: str, on_board: bool = False, view: str = "") -> tuple[dict | None, Scan]:
    """A share's row and the scan behind it, from Top performers or from the section on
    screen. `view` asks for the same share on another range."""
    if view:
        return ranged.get((symbol, view), (None, current))
    if on_board and symbol in beside:
        return beside[symbol]
    return find_row(symbol), current


def offer(r: dict) -> dict | None:
    """The plan the engine itself stands behind: the section's usual hold, as in the tests, or
    on 15-minute candles the one that is out by 3:15 pm."""
    if r.get("view", ranges.LONG) != ranges.LONG:
        return r["plan"] or r["exact"]
    return r.get("usual") and r["exact"] or r["plan"]


def _facts(row: dict, s: Scan | None = None) -> dict:
    """What the AI sees: public market facts, never your holdings or balance."""
    s, symbol = s or current, row["symbol"]
    h = s.health.get(symbol, {})
    # For a share you own, words like HOLD or PART SELL would give that away.
    signal = {} if row["owned"] else {"signal": row["action"], "signal_reason": row["action_why"]}
    r = ranges.RANGES[s.view]
    return {"votes_look_ahead": f"{r.label}, from {r.candle}" if s.view != ranges.LONG else "months, from daily candles", "company": row["name"], "sector": row["sector"], "price": row["price"], "buy_votes_pct": row["buy"],
            "past_hit_rate_pct": row["hit"], "average_hit_rate_pct": row["base"], "business_health": row["health"], "health_scores": h.get("pillars", {}),
            "accounts": {m[0]: f"{m[1]}{m[2]}" for m in h.get("metrics", []) if m[1] is not None}, "warnings": row["warnings"],
            "strategies": {v["label"]: v["score"] for v in ensemble.votes(s.signals, symbol) if v["score"] is not None and abs(v["score"]) > 0.3},
            "plan": {k: row["plan"][k] for k in ("label", "entry", "stop", "target", "rr", "days")} if row["plan"] else None,
            **({"fair_value": value.brief(v)} if (v := fair_value(row, s)) else {}), **signal, "news_word_count_tone": row["news"]["word"],
            "headlines": [f"{n['date']}: {n['title']}" for n in _headlines(row, s)[:8]]}


def fair_value(row: dict, s: Scan | None = None) -> dict | None:
    """What the company may be worth. For reading only: no vote, plan or signal uses it."""
    item = (s or current).items.get(row["symbol"])
    if row["kind"] != "equity" or not item:
        return None
    try:
        return value.assess(row["symbol"], db.cache_get(f"fund:{row['symbol']}", 60 * 86400), row["price"], item.get("mcap") or 0.0, item["close"])
    except Exception as exc:  # odd accounts must never cost you the rest of the page
        log.warning("Fair value: %s", type(exc).__name__, exc_info=True)
        return None


def _headlines(row: dict, s: Scan | None = None) -> list[dict]:
    """This company's headlines: our own news first, Yahoo's when we found none."""
    if row["kind"] != "equity":
        return []
    return (s or current).news.get(row["symbol"]) or [{**n, "tone": news.tone(n["title"], True)} for n in fundamentals.headlines(row["symbol"])]


def _all_plans(symbol: str, s: Scan | None = None, row: dict | None = None) -> dict[str, dict]:
    """The plan for every holding period, worked out once per scan."""
    s, row = s or current, row or find_row(symbol)
    if symbol not in s.plans:
        f, item = s.panel.frame(symbol), s.items[symbol]
        zones, edge, made = plan.levels(f, row["price"]), _lead(s, symbol), {}
        keys = [k for k in plan.EVERY if k != "intraday" or item["series"] == "EQ"]
        # Votes for the next day say nothing about the next three months, so other periods claim no edge.
        mine = keys if s.view == ranges.LONG else [k for k in keys if ranges.of(k) == s.view]
        for part, lead in ((mine, edge), ([k for k in keys if k not in mine], 0.0)):
            if part:
                made |= plan.make_all(f, symbol, row["price"], lead, cost_of(row["kind"]), zones, config.get("futures"), part, cost_of(row["kind"], "MIS"))
        made = {k: made[k] for k in keys if k in made}
        if item["series"] == "EQ":
            short = row["short"] or plan.make_short(f, symbol, row["price"], s.moves["mean"] if s.view == ranges.LONG and s.trend[symbol]["falling"] else 0.0, cost_of(row["kind"], "MIS"), zones, config.get("futures"))
            if short:
                made["SHORT"] = short
        s.plans[symbol] = made
    return s.plans[symbol]


def ai_note(symbol: str, on_board: bool = False, view: str = "") -> dict | None:
    return ranged_notes.get((symbol, view)) if view else (board_notes if on_board else notes).get(symbol)


def ask_ai(symbol: str, on_board: bool = False, view: str = "") -> dict:
    row, s = _find(symbol, on_board, view)
    if not row or not s.signals:
        raise brain.BrainError("Scan this section first")
    found = ai_note(symbol, on_board, view)
    if found is None:
        found = opinion(row, s)
        if view:
            ranged_notes[symbol, view] = found
        else:
            (board_notes if on_board else notes)[symbol] = found
    return found


def opinion(row: dict, s: Scan) -> dict:
    """The AI's view of one share from any scan."""
    symbol = row["symbol"]
    short = row["action"] == "SELL" and not row["owned"] and bool(row["short"])
    p, zones = row["short"] if short else row["exact"] or row["plan"], plan.levels(s.panel.frame(symbol), row["price"])
    stops, targets, periods = [], [], []
    facts = _facts(row, s)
    if short and p:
        stops, targets = [p["stop"]], [p["target"]]
    else:
        plans = _all_plans(symbol, s, row)
        periods = [k for k in plan.PERIODS if k in plans and k != "5Y"]
        facts["period_options"] = [{"hold": plan.EVERY[k].span, **{a: plans[k][b] for a, b in (("target_pct", "gain_pct"), ("stop_pct", "risk_pct"), ("chance_of_target", "p_target"), ("chance_of_stop", "p_stop"), ("average_result_pct", "ev_pct"))}} for k in periods]
        facts["engine_pick"] = plan.EVERY[row["period"]].label if row["period"] else None
    if p and not short:  # choices stay close to the computed plan, and always on the right side
        stops = [p["stop"]] + [plan.tick(z["price"] - 0.25 * zones["atr"]) for z in zones["support"]]
        targets = [p["target"]] + [plan.tick(z["price"] - 0.1 * zones["atr"]) for z in zones["resistance"]]
        risk, gain = p["entry"] - p["stop"], p["target"] - p["entry"]
        stops = [x for i, x in enumerate(stops) if i == 0 or 0.6 * risk <= p["entry"] - x <= 1.4 * risk][:4]
        targets = [x for i, x in enumerate(targets) if i == 0 or 0.6 * gain <= x - p["entry"] <= 1.4 * gain][:4]
    out = brain.explain(facts, stops, targets, periods)
    out["period_label"] = plan.EVERY[out["period"]].label if out["period"] else None
    if p and not short and out["stop"] and out["target"]:
        rr = (out["target"] - p["entry"]) / (p["entry"] - out["stop"])
        out["rr"] = round(rr, 2)
        if rr < plan.EVERY[p["style"]].min_rr:
            out["stop"] = out["target"] = None  # reward too small for the risk
    out["buy"] = max(1, min(99, row["buy"] + out["tilt"]))
    out["headlines"] = _headlines(row, s)[:8]
    return out


def warm_ai(on_board: bool = False) -> None:
    """After a scan, prepare the AI view for the strongest few in the background."""
    n, newest = config.get("ai_auto_top"), lambda: board["at"] if on_board else current.at
    rows, stamp = sorted((r for r, _ in beside.values()), key=lambda r: -r["buy"]) if on_board else current.rows if current.signals else [], newest()
    if not config.get("ai_enabled") or not n:
        return
    for row in [r for r in rows if r["action"] in ("BUY", "SELL", "PART SELL", "ADD")][:n]:
        if newest() != stamp:
            return
        try:
            ask_ai(row["symbol"], on_board)
        except brain.BrainError:
            return


def detail(symbol: str, on_board: bool = False, view: str = "") -> dict:
    row, s = _find(symbol, on_board, view)
    if not row:
        raise ValueError("Scan this section first")
    out = {"row": row, "at": s.at, "ai": ai_note(symbol, on_board, view), "board": on_board and symbol in beside, "asked": view, "base": _find(symbol, on_board)[1].view,
           "ready": [v for k, v in ranged if k == symbol]}
    if s.panel is not None and symbol in s.panel.close.columns:
        f = s.panel.frame(symbol).iloc[-260:]
        out["candles"] = [[d.date().isoformat(), *(round(float(x), 2) for x in v[:4]), int(v[4])] for d, v in zip(f.index, f.to_numpy())]
    if s.signals:
        f = s.panel.frame(symbol)
        out["votes"] = ensemble.votes(s.signals, symbol)
        out["gauge"] = {"buy": row["lean"], **ensemble.gauge(out["votes"])}
        out["zones"] = plan.levels(f, row["price"])
        out["health"] = s.health.get(symbol)
        out["value"] = fair_value(row, s)
        edge = s.calib.lookup(_score(s, symbol))
        out["view"] = about(s)
        out["edge"] = {"hit": round(100 * edge["hit"], 1), "base": round(100 * edge["base"], 1), "mean": round(100 * edge["mean"], 2), "samples": edge["samples"]}
        out["plans"] = _all_plans(symbol, s, row)
        out["news"] = _headlines(row, s)[:12]
    return out


# ---------- Reanalyze: is each holding still worth its planned time? ----------

def _home(symbol: str) -> str | None:
    return next((seg for seg in ("large", "mid", "small", "etf") if any(r["symbol"] == symbol for r in universe.members(seg))), None)


def reanalyze(held: list[dict], mode: str = "test") -> None:
    """Judge every share held against its neighbours, with today's prices."""
    out = review(held, True)
    last_review.clear()
    last_review.update(at=time.time(), rows=out)
    reviews.keep(mode, out, last_review["at"])


def review(held: list[dict], by_range: bool = False) -> list[dict]:
    """The same check, without changing what is on the screen. `by_range` judges each share
    on the candles of its own planned holding time. The automation does not use that: its
    exits are the ones that were tested, on daily candles."""
    job.say("Finding where each holding belongs")
    groups: dict[tuple[str, str], list[dict]] = {}
    for h in held:
        home = _home(h["symbol"]) if h["kind"] in ("equity", "etf") else None
        if home:
            groups.setdefault((home, ranges.of(h["plan"]["period"]) if by_range and h["plan"] else ranges.LONG), []).append(h)
    out = []
    for (seg, view), mine in groups.items():
        job.say(f"Checking your {universe.SEGMENTS[seg]} holdings against similar ones")
        names = {i["symbol"]: i for h in mine for i in universe.around(seg, h["symbol"])}
        s = Scan()
        s.segment, s.view, s.items, s.lesson = seg, view, names, lesson(seg, view=view)
        s.panel = prices.load_panel(list(names), progress=job.tick)
        if ranges.RANGES[view].minutes:
            _load_bars(s)
        _signals(s, "etf" if seg == "etf" else "equity")
        s.health = fundamentals.assess_many([names[h["symbol"]] for h in mine], job.tick) if seg != "etf" else {}
        s.news = news.for_many([names[h["symbol"]] for h in mine])
        quotes = feeds.quotes([names[h["symbol"]] for h in mine])
        for h in mine:
            out.append(_review(s, h, quotes) if h["symbol"] in s.panel.close else {"symbol": h["symbol"], "verdict": "", "why": "No price history to judge it by"})
    return out + [{"symbol": h["symbol"], "verdict": "", "why": "Only shares and ETFs can be reanalyzed"} for h in held if h["symbol"] not in {r["symbol"] for r in out}]


def _review(s: Scan, h: dict, quotes) -> dict:
    symbol, item = h["symbol"], s.items[h["symbol"]]
    f = s.panel.frame(symbol)
    price, _ = _live_price(item, quotes, f)
    out = {"symbol": symbol, "name": item["name"], "price": round(price, 2), "avg": h["avg"], "stop": h["stop"], "target": h["target"], "plan": h["plan"], "qty": h["qty"], "hit": h.get("hit"), "line": h.get("line")}
    if h["qty"] < 0 or h.get("product") == "MIS":
        return out | {"verdict": "", "why": "Same-day trade: it closes by 3:15 pm, so there is no longer period to check"}
    health = s.health.get(symbol) or {"verdict": "Fund"}
    buy, sell = ensemble.split_votes(float(s.signals.bull[symbol].iloc[-1]), float(s.signals.bear[symbol].iloc[-1]))
    edge, r = _lead(s, symbol), ranges.RANGES[s.view]
    mood, futures = news.lean(s.news.get(symbol, [])), config.get("futures")
    left = h["plan"]["left"] if h["plan"] else None
    cost, turnover = cost_of(h["kind"]), float((f["close"] * f["volume"]).iloc[-20:].mean())
    style, _ = _style(s, item, health, 100 * plan.atr_last(f) / price, turnover)
    plans = plan.make_all(f, symbol, price, edge, cost, paths=futures, keys=list(plan.PERIODS))
    rides = bool(h.get("hit"))  # it passed its target early and is held on, so the target is no exit any more
    now = plan.check(f, symbol, price, h["stop"], None if rides else h["target"], left, edge, futures) if left else None
    line = h.get("line")  # its stop counts only at the closing price, and only this line at once
    dips = bool(line and line < price <= h["stop"])
    hit = "emergency line" if line and price <= line else "stop loss" if h["stop"] and price <= h["stop"] and not dips else "target" if h["target"] and price >= h["target"] and not rides else ""
    # Selling costs the same today or later, so waiting pays once the result before costs is above zero.
    pays = {k: p for k, p in plans.items() if p["ev_pct"] + 100 * cost > 0}
    best = pays.get(plan.best_period(pays, style, usual_hold(s.segment, style))) or max((p for k, p in pays.items() if k != "5Y"), key=lambda p: p["pace"], default=None)
    if hit:
        verdict, why = "sell", f"The price is already past your {hit}, so the exit is due now"
    elif buy < 100 * backtest.LEAVE:  # the same exit as in the backtest and the live bot
        verdict, why = "sell", f"Buy votes{'' if s.view == ranges.LONG else f' on {r.candle}'} fell to {buy}%, below the {100 * backtest.LEAVE:.0f}% needed to keep it"
    elif dips:
        verdict, why = "keep", f"The price is below your stop loss of {h['stop']:,.2f}, but only the closing price counts. If it closes there, it is sold the next trading day"
    elif rides:
        verdict, why = "keep", f"It passed its target of {h['target']:,.2f} early and is held on for more. It is sold if it {'closes below' if line else 'falls to'} {h['stop']:,.2f}"
    elif now and now["ev_pct"] > 0:
        verdict, why = "keep", f"Waiting the planned {left} more trading day{'s' if left != 1 else ''} still pays a little on average" + (f". For a fresh purchase today the engine would choose {best['label']}" if best and best["style"] != h["plan"]["period"] else "")
    elif best:
        reason = "It has no holding period yet" if not h["plan"] else "The planned time is over" if not left else "Waiting out the planned time no longer pays on average"
        usual = best["style"] == usual_hold(s.segment, style)
        verdict, why = "change", f"{reason}. " + (f"{best['label']} is the usual hold for {universe.SEGMENTS[s.segment].lower()}s, and it still pays on average" if usual else f"{best['label']} looks best from today's price")
    else:
        verdict, why = "sell", "No holding period has a positive average result from today's price"
    return out | {"verdict": verdict, "why": why, "now": now, "left": left, "buy": buy, "sell": sell, "health": health["verdict"], "news": mood, "headlines": s.news.get(symbol, [])[:5], "atr": round(plan.atr_last(f), 2), "best": best["style"] if best and verdict != "sell" else None,
                  "options": [plans[k] for k in plan.PERIODS if k in plans], "sim": futures}


def _stretches(first: int, last: int) -> list[tuple[int, int]]:
    """Years split into runs of about five, so that a long test fits in memory."""
    out = []
    while last - first >= 6:
        out.append((first, first + 4))
        first += 5
    return [*out, (first, last)]


def _backtest_years(segment: str, count: int, sector: str, options: dict, years: tuple[int, int]) -> None:
    """The backtest over whole calendar years. Each stretch learns from the year before it."""
    today, sized = clock.now().date(), segment in universe.SIZE
    if sized and count > (known := past.longest(segment)):
        raise RuntimeError(f"For chosen years, the lists of the past hold {known} companies of this section. Choose {known} or fewer")
    end = min(date(years[1], 12, 31), today)
    job.say("Choosing the companies")
    if sized:
        tags = {i["symbol"]: i["sector"] for s in universe.SIZE for i in universe.members(s)} if sector else {}
        parts, kind = past.groups(segment, count, tags, sector), "equity"
    else:
        items, _ = universe.pick(segment, count, sector)
        parts, kind = [(date(2007, 1, 1), [i["symbol"] for i in items])], items[0]["kind"] if items else "equity"
    base = prices.load_since_2007([prices.INDEX, NIFTY_FUND], end)
    if len(base) < 2:
        raise RuntimeError("Could not load NIFTY 50 history. Check your internet connection.")
    index, fund = past.nifty(base[prices.INDEX]["close"]), past.nifty(base[NIFTY_FUND]["adj"])
    rules = backtest.Rules(slippage_bps=config.get("slippage_bps"), max_pct=config.get("max_position_pct"), kind=kind, **{"capital": config.get("test_capital"), **options})
    done, covers, wanted = [], [], set()
    runs = _stretches(*years)
    for a, b in runs:
        label = f"{a} to {b}: " if len(runs) > 1 else ""
        begin, stop = pd.Timestamp(a, 1, 1), min(pd.Timestamp(b, 12, 31), pd.Timestamp(end))
        lo = max(0, int(index.index.searchsorted(begin)) - backtest.WARMUP)
        window = index.iloc[lo:int(index.index.searchsorted(stop, side="right"))]
        if len(window) < backtest.WARMUP + 40:
            raise RuntimeError("Choose a period with at least two months of trading in it")
        use = [x for x in past.current(parts, window.index[0].date()) if x[0] <= stop.date()]
        symbols = list(dict.fromkeys(s for _, found in use for s in found))
        gone = past.left_prices(symbols) if sized else {}
        job.say(f"{label}Loading prices for {len(symbols)} companies")
        live = [s for s in symbols if s not in gone]
        got = prices.load_since_2007(live, end, job.tick)
        frames = {s: x for s in live if (x := past.repaired(s, got.get(s)) if sized else got.get(s)) is not None}
        frames = {s: f[(f.index >= window.index[0]) & (f.index <= stop)] for s, f in ({s: prices._join_events(f) for s, f in frames.items()} | gone).items()}
        frames = {s: f for s, f in frames.items() if len(f) >= 20}
        if len(frames) < 8:
            raise RuntimeError(f"Only {len(frames)} of these had started trading by {b}. Choose a later start year")
        # Yahoo's NIFTY history misses a few days. Most stocks trading means it was one.
        busy = pd.concat([pd.Series(1, index=f.index) for f in frames.values()]).groupby(level=0).sum()
        days = window.index.union(busy.index[busy > 0.6 * busy.rolling(20, min_periods=1).median()])
        p = prices.panel(frames, window.reindex(days).ffill())
        if sized:
            p.member = past.table(use, p.close.index, p.close.columns)
            covers.append(past.coverage(use, p.close, p.close.index[backtest.WARMUP:]))
            wanted |= set(symbols)
        job.say(f"{label}Running 20 strategies")
        sig = ensemble.build(p)
        job.say(f"{label}Replaying history, the engine first and then each strategy")
        done.append(backtest.replay(p, sig, rules, job.tick, fund))
        del p, sig, frames, got
    cover = None
    if covers:
        total = sum(c["days"] for c in covers)
        cover = {"names": len(wanted), "missing": sorted({s for c in covers for s in c["missing"]}), "left": sorted({s for c in covers for s in c["left"]}),
                 "priced_pct": round(sum(c["priced_pct"] * c["days"] for c in covers) / total, 1), "last_list": covers[-1]["last_list"],
                 "by_value": any(c["by_value"] for c in covers), "late": (end - parts[-1][0]).days > 200}
    _publish(backtest.report(done, rules, True), segment, sector, len(wanted) or len(symbols), rules, cover, len(runs))


def _publish(result: dict, segment: str, sector: str, count: int, rules, cover, stretches: int = 1) -> None:
    result.update(segment=segment, sector=sector, count=count, capital=rules.capital, at=time.time(), exits=rules.exits, futures=rules.futures, cover=cover, stretches=stretches)
    if not math.isfinite(result["stats"].get("cagr", 0.0)):
        raise RuntimeError("The test produced no usable result")
    last_backtest.clear()
    last_backtest.update(result)


def run_day_backtest(segment: str, count: int, sector: str, options: dict) -> None:
    """The backtest of the Intraday mood, on as many 15-minute candles as there are."""
    job.say("Choosing the companies")
    items = [i for i in universe.pick(segment, count, sector)[0] if i["series"] == "EQ"]  # others may not be bought and sold on one day
    if len(items) < 8:
        raise RuntimeError("A backtest needs at least 8 companies that can be traded on the same day")
    r = daytest.VIEW
    job.say("Loading daily prices")
    daily = prices.load_panel([i["symbol"] for i in items], progress=job.tick)
    items = [i for i in items if i["symbol"] in daily.close.columns]
    job.say(f"Loading {r.candle}")
    p = bars.panel(items, r.minutes, r.per_day, job.tick)
    job.say("Running 20 strategies")
    sig = ensemble.build(p, ahead=r.ahead)
    rules = backtest.Rules(slippage_bps=config.get("slippage_bps"), max_pct=config.get("max_position_pct"), kind=items[0]["kind"], exits=r.style, **{"capital": config.get("test_capital"), **options})
    job.say("Replaying each day, the engine first and then each strategy")
    _publish(daytest.lab(p, daily, sig, rules, job.tick), segment, sector, len(items), rules, None)


def run_backtest(segment: str, count: int, sector: str, options: dict, years: tuple[int, int] | None = None) -> None:
    if years:
        return _backtest_years(segment, count, sector, options, years)
    job.say("Choosing the companies")
    parts, extra = None, {}
    if segment in universe.SIZE and count <= past.longest(segment):  # the companies in the group at the time, not today's
        since = clock.now().date() - timedelta(days=5 * 366)
        tags = {i["symbol"]: i["sector"] for s in universe.SIZE for i in universe.members(s)} if sector else {}
        parts = past.current(past.groups(segment, count, tags, sector), since)
        symbols, kind = list(dict.fromkeys(s for _, found in parts for s in found)), "equity"
        extra = past.left_prices(symbols)
    else:
        items, _ = universe.pick(segment, count, sector)
        symbols, kind = [i["symbol"] for i in items], items[0]["kind"] if items else "equity"
    if len(symbols) < 8:
        raise RuntimeError("A backtest needs at least 8 companies")
    job.say(f"Loading 5 years of prices for {len(symbols)} companies" if parts else "Loading 5 years of prices")
    p = prices.load_panel([s for s in symbols if s not in extra], progress=job.tick, extra=extra)
    if len(p.symbols) < 8 or p.close.notna().sum().median() < 400:
        raise RuntimeError("These stocks do not have enough history to test")
    cover = None
    if parts:
        p.member = past.table(parts, p.close.index, p.close.columns)
        cover = past.coverage(parts, p.close, p.close.index[backtest.WARMUP:])
        cover["late"] = (p.close.index[-1].date() - parts[-1][0]).days > 200
    job.say("Running 20 strategies")
    sig = ensemble.build(p)
    rules = backtest.Rules(slippage_bps=config.get("slippage_bps"), max_pct=config.get("max_position_pct"), kind=kind, **{"capital": config.get("test_capital"), **options})
    fund = prices.load([NIFTY_FUND]).get(NIFTY_FUND)
    job.say("Replaying history, the engine first and then each strategy")
    result = backtest.lab(p, sig, rules, job.tick, fund["close"] if fund is not None and len(fund) > 1000 else None)
    _publish(result, segment, sector, len(p.symbols), rules, cover)

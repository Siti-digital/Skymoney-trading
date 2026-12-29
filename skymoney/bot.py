"""The live bot: watches the shares you choose all day and says Buy, Hold, Sell or Watch.

Prices refresh every two seconds. Once a minute all 20 strategies run again, with
today's unfinished price as the newest day. The signal you see changes only when a
15-minute candle closes, because votes read every minute flicker around the bar.

A Buy comes with a stop, a target and a time limit, and the bot follows it to its end:
Buy or Hold until the price reaches the stop or the target, the time is over, or buy
votes fall below 35% (diary, test 7). Then it says Sell for the rest of that day.

In the Intraday mood the strategies read 15-minute candles instead, so they run when one
closes and not every minute. A Buy is then for the same day: it is not given after 2:30 pm,
and it ends at its stop, at its target, when the votes turn, or at 3:15 pm. There the bot
also says Short sale: sell first, buy back the same day. It is followed in the same way,
turned around, and its results are counted apart from the Buys. What the bot
said in the other mood is kept, and is taken up again when you switch back.

It only talks. It makes no trades, not even virtual ones, and nothing here can reach
a broker. It must stay that way.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

import pandas as pd

from . import backtest, brain, clock, config, db, holding, scanner
from .analysis import ensemble, fundamentals, locks, ranges
from .data import bars, feeds, funds, indices, news, prices, universe, watch
from .data.prices import FIELDS, INDEX, Panel
from .money import rupees

log = logging.getLogger("skymoney")
MOST = 40  # shares watched at once
CANDLE = 15  # minutes
LEAVE = round(100 * backtest.LEAVE)  # buy votes, in %, below which a Buy is over
ASKS = 10  # AI questions a day
MOST_AROUND = 190  # shares and neighbours in the Intraday mood: each costs a request for today's candles
LAST_BUY = 14 * 60 + 30  # no same-day Buy after 2:30 pm
SAID = {"SHORT": "Short sale", "COVER": "Buy back"}
WATCHED = 10.0  # the page counts as open for this long after it last asked
# Usual share of a day's trading done by the end of each 15-minute candle.
# Measured on 60 mid caps through 2025.
DONE = (0.098, 0.159, 0.208, 0.251, 0.290, 0.327, 0.359, 0.392, 0.423, 0.454, 0.484, 0.514, 0.544, 0.573, 0.600, 0.627, 0.654, 0.681, 0.709, 0.738, 0.770, 0.803, 0.842, 0.911, 1.0)

_lock = threading.RLock()
_groups: dict[str, scanner.Scan] = {}  # one for each section, holding finished days only
_rows: dict[str, dict] = {}  # what the last look said about each share
_yours: set[str] = set()  # shares in your own portfolio at the last candle: these say HOLD or SELL
_ready: tuple = ()  # (day, shares, range) the groups were built for
_seen: tuple = ()  # (day, candles closed) at the last look
_asked = 0.0
_ask: list[tuple[int, dict, scanner.Scan]] = []
board: dict = {"at": 0.0, "looked": 0.0, "stage": "", "error": "", "open": False}


# ---------- today's unfinished day ----------

def closed(at: datetime) -> int:
    """How many of today's 25 candles have closed."""
    return max(0, min(25, (at.hour * 60 + at.minute - 555) // CANDLE))


def done(at: datetime) -> float:
    """The usual share of a day's trading that is over by now."""
    past = max(0.0, min(25.0, (at.hour * 60 + at.minute + at.second / 60 - 555) / CANDLE))
    k = min(24, int(past))
    before = DONE[k - 1] if k else 0.0
    return max(0.03, before + (DONE[k] - before) * (past - k))


def fresh(q, at: datetime) -> bool:
    return bool(q) and datetime.fromtimestamp(q.ts, clock.IST).date() == at.date()


def split_today(q, before: float) -> bool:
    """A split or bonus takes effect today: the exchange has restated yesterday's close,
    and our history will follow tomorrow."""
    return bool(q and q.prev_close) and not 0.85 < q.prev_close / before < 1.18


def unfinished(p: Panel, quotes: dict, at: datetime) -> Panel:
    """The same table with today so far as its newest day. Volume is scaled up to a
    full day, or every morning would look like nobody wants to trade. On a holiday
    NIFTY does not trade, and there is no day to add."""
    day, nifty = pd.Timestamp(at.date()), quotes.get(INDEX)
    if p.close.index[-1] >= day or not fresh(nifty, at):
        return p
    part, last, new = done(at), p.close.iloc[-1], {k: {} for k in FIELDS}
    for s in p.symbols:
        q, before = quotes.get(s), float(last[s])
        if fresh(q, at) and before > 0 and 0.6 < q.price / before < 1.6 and not split_today(q, before):
            bar = (q.open or q.price, max(q.high, q.price), min(q.low or q.price, q.price), q.price, q.volume / part)
        else:
            bar = (before,) * 4 + (0.0,)
        for k, v in zip(FIELDS, bar):
            new[k][s] = v
    parts = {k: pd.concat([getattr(p, k), pd.DataFrame(new[k], index=[day])[p.symbols]]) for k in FIELDS}
    return Panel(**parts, index=pd.concat([p.index, pd.Series([nifty.price], index=[day])]),
                 dividend=None if p.dividend is None else pd.concat([p.dividend, pd.DataFrame(0.0, index=[day], columns=p.symbols)]))


# ---------- the list ----------

def watching() -> list[dict]:
    return db.rows("SELECT * FROM bot_watch ORDER BY added, symbol")


def add(symbols: list[str]) -> int:
    """Returns how many were new. Raises when the list is full."""
    have = {r["symbol"] for r in watching()}
    new = [s for s in dict.fromkeys(symbols) if s not in have]
    for s in new:
        if not scanner._home(s):
            raise ValueError(f"The bot covers large, mid and small caps and ETFs. {s} is in none of them")
    if len(have) + len(new) > MOST:
        raise ValueError(f"The bot can watch {MOST} shares at once. Remove some first")
    with db.tx() as c:
        c.executemany("INSERT INTO bot_watch(symbol, added) VALUES(?,?)", [(s, time.time()) for s in new])
    return len(new)


def remove(symbol: str) -> None:
    with _lock:
        with db.tx() as c:
            c.execute("DELETE FROM bot_watch WHERE symbol=?", (symbol,))
        _rows.pop(symbol, None)


# ---------- following one Buy to its end ----------

def levels(close: pd.Series, call: dict) -> dict:
    """The price, stop and target of a Buy in today's money. A split or bonus since then
    rescales the whole price history, and these with it."""
    then = close[close.index <= pd.Timestamp(call["day"])].dropna()
    factor = call["base"] / float(then.iloc[-1]) if len(then) else 1.0
    factor = factor if abs(factor - 1) > 0.03 else 1.0
    return {k: call[k] / factor for k in ("price", "stop", "target")}


def reached(p: Panel, symbol: str, call: dict, at: dict) -> tuple[str, float]:
    """(what ended the Buy, at which price), also on a day the app was closed.
    A day that touched both levels counts as the stop."""
    born = pd.Timestamp(datetime.fromtimestamp(call["at"], clock.IST).date())
    for day in p.close.index[p.close.index >= born]:
        first, high, low, close = (float(getattr(p, k).at[day, symbol]) for k in ("open", "high", "low", "close"))
        if day == born:  # the hours before the Buy do not count
            first = high = low = close
        if low <= at["stop"]:
            return "stop", min(at["stop"], first)
        if high >= at["target"]:
            return "target", max(at["target"], first)
    return ("time", float(p.close[symbol].iloc[-1])) if holding.sessions_since(call["at"]) >= call["days"] else ("", 0.0)


def result(call: dict, at: dict, price: float) -> float:
    """How a Buy or a short sale ended, in % before costs. A short sale gains when the price falls."""
    return (-100 if call.get("short") else 100) * (price / at["price"] - 1)


def ending(way: str, call: dict, at: dict, price: float, buy: int) -> str:
    if call.get("short"):
        why = {"stop": f"The price rose to the stop of {rupees(at['stop'], 2)}", "target": f"The price fell to the target of {rupees(at['target'], 2)}",
               "time": "A short sale is bought back by 3:15 pm", "votes": f"Sell votes fell to {100 - buy}%, below the {LEAVE}% needed to keep it"}[way]
        gain = result(call, at, price)
        return f"{why}. The short sale of {_date(call['at'])} at {rupees(at['price'], 2)} ended with a {'gain' if gain >= 0 else 'loss'} of {abs(gain):.1f}%, before costs"
    why = {"stop": f"The price reached the stop of {rupees(at['stop'], 2)}", "target": f"The price reached the target of {rupees(at['target'], 2)}",
           "time": "A same-day trade ends by 3:15 pm" if call["days"] == 1 else f"The planned {call['days']} trading days are over", "votes": f"Buy votes fell to {buy}%, below the {LEAVE}% needed to keep it"}[way]
    gain = result(call, at, price)
    return f"{why}. The Buy of {_date(call['at'])} at {rupees(at['price'], 2)} ended {abs(gain):.1f}% {'higher' if gain >= 0 else 'lower'}, before costs"


def _date(ts: float) -> str:
    d = datetime.fromtimestamp(ts, clock.IST)
    return f"{d.day} {d:%b}"


# ---------- the slow part: once a minute ----------

def prepare(day: date, say=lambda text: None) -> None:
    """Load finished days, accounts and news for every share watched, with the
    neighbours each is judged against."""
    global _ready
    view = scanner.mood()
    _switch(view)
    names = tuple(sorted(r["symbol"] for r in watching()))
    homes: dict[str, list[str]] = {}
    for s in names:
        home = scanner._home(s)
        if home:
            homes.setdefault(home, []).append(s)
    made, near = {}, 30
    neighbours = lambda seg, mine, near: {i["symbol"]: i for s in mine for i in universe.around(seg, s, near)}  # noqa: E731
    if view != ranges.LONG:
        near = next((n for n in (30, 20, 12) if sum(len(neighbours(seg, mine, n)) for seg, mine in homes.items()) <= MOST_AROUND), 8)
    for seg, mine in homes.items():
        say(f"Loading {universe.SEGMENTS[seg]} prices")
        old = _groups.get(seg)
        around = neighbours(seg, mine, near)
        if old and _ready and _ready[0] == day and _ready[2] == view and set(old.items) == set(around) and set(old.mine) == set(mine):
            made[seg] = old
            continue
        g = scanner.Scan()
        g.segment, g.items, g.mine, g.view = seg, around, mine, view
        g.lesson = scanner.lesson(seg, say, lambda done, total: None, view)
        g.panel = prices.load_panel(list(around))
        g.mine = [s for s in mine if s in g.panel.close.columns and pd.notna(g.panel.close[s].iloc[-1])]
        say("Reading accounts and news")
        g.health = fundamentals.assess_many([around[s] for s in g.mine]) if seg != "etf" else {}
        g.news = news.for_many([around[s] for s in g.mine]) if seg != "etf" else {}
        made[seg] = g
    with _lock:
        _groups.clear()
        _groups.update(made)
        _ready = (day, names, view)


def _switch(view: str) -> None:
    """Put the words of the other mood away, and take out the ones kept for this mood. A Buy
    meant for six months must not be ended by a bad afternoon, nor the other way round."""
    with _lock, db.tx() as c:
        for r in watching():
            if r["view"] == view:
                continue
            kept = json.loads(r["kept"] or "{}")
            kept[r["view"]] = {k: r[k] for k in ("signal", "since", "why", "call", "ended")}
            now = kept.pop(view, None) or {"signal": "", "since": 0, "why": "", "call": None, "ended": 0}
            c.execute("UPDATE bot_watch SET view=?, kept=?, signal=?, since=?, why=?, call=?, ended=? WHERE symbol=?", (view, json.dumps(kept), *now.values(), r["symbol"]))
            _rows.pop(r["symbol"], None)


def reached_today(f: pd.DataFrame, call: dict, at: dict, now: datetime) -> tuple[str, float]:
    """The same for a same-day Buy or short sale, on the 15-minute candles since it was given."""
    side = -1 if call.get("short") else 1
    born = pd.Timestamp(datetime.fromtimestamp(call["at"], clock.IST).replace(tzinfo=None))
    end = born.normalize() + pd.Timedelta(hours=15, minutes=15)
    start = born.floor("15min")  # most are given just as a candle closes. In the middle of one, that one does not count
    seen = f[(f.index >= (start if born - start < pd.Timedelta(seconds=120) else start + pd.Timedelta(minutes=CANDLE))) & (f.index < end)]
    for first, high, low in seen[["open", "high", "low"]].itertuples(index=False):
        if (high >= at["stop"]) if side < 0 else (low <= at["stop"]):
            return "stop", side * min(side * at["stop"], side * first)
        if (low <= at["target"]) if side < 0 else (high >= at["target"]):
            return "target", side * max(side * at["target"], side * first)
    over = pd.Timestamp(now.replace(tzinfo=None)) >= end
    return ("time", float(seen["close"].iloc[-1]) if len(seen) else at["price"]) if over else ("", 0.0)


def word(row: dict, saved: dict, at: dict | None, own: bool, today: date) -> tuple[str, str]:
    """What one look says about one share, and why. `saved` is its line in the list, `at` the
    levels of the Buy it follows, and `own` whether the share is in your portfolio."""
    votes = f"buy votes are {row['buy']}%"
    if at and json.loads(saved["call"]).get("short"):
        return "SHORT", f"Sold short on {_date(json.loads(saved['call'])['at'])} at {rupees(at['price'], 2)}. Now sell votes are {100 - row['buy']}%. Buy it back below {LEAVE}%, at its stop, at its target or by 3:15 pm"
    if at:
        if saved["signal"] == "BUY" and row["buy"] >= config.get("min_buy_pct") and not own:
            return "BUY", saved["why"]
        return "HOLD", f"It gave a Buy on {_date(json.loads(saved['call'])['at'])} at {rupees(at['price'], 2)}. Now {votes}. It turns to Sell below {LEAVE}%, at its stop or at its target"
    if saved["ended"] and datetime.fromtimestamp(saved["ended"], clock.IST).date() == today:
        return "COVER" if saved["signal"] == "COVER" else "SELL", saved["why"]  # nothing new on the same day
    if own:
        if row["buy"] < LEAVE:
            return "SELL", f"Buy votes fell to {row['buy']}%, below the {LEAVE}% needed to keep it"
        return "HOLD", f"You own it, and {votes}. This turns to Sell below {LEAVE}%"
    if row["action"] == "SELL" and row.get("view", ranges.LONG) != ranges.LONG and row.get("short"):
        if row["kind"] == "equity" and (odd := universe.risky(row["symbol"], row["price"])):
            return "WATCH", f"Votes say sell, but it is not one to sell short. {odd}: it can lock at its daily limit, and then you cannot buy it back"
        return "SHORT", f"{row['action_why']}. If it locks at its upper daily limit, you cannot buy it back"
    return row["action"], row["action_why"]


def _candles(at: datetime, running: bool) -> dict[str, Panel] | None:
    """Today's 15-minute candles for every group, or None while the newest one is still on its way."""
    r, out = ranges.RANGES["1D"], {}
    for seg, g in list(_groups.items()):
        out[seg] = p = bars.panel(list(g.items.values()), r.minutes, r.per_day, past=running)
        if running and closed(at) and p.close.index[-1] < pd.Timestamp(at.date()) + pd.Timedelta(minutes=555 + CANDLE * (closed(at) - 1)):
            return None
    return out


def look(quotes: dict, at: datetime, candle: bool, tell=lambda text, tone="good": None) -> bool:
    """Run every strategy once. At a candle close the signals may change. False when the
    newest candle has not arrived yet, so that it is tried again."""
    stamp, day = at.timestamp(), any(g.view != ranges.LONG for g in list(_groups.values()))
    if day and not candle:  # 15-minute votes cannot change between candles
        board.update(looked=stamp)
        return True
    short = _candles(at, bool(quotes)) if day else {}
    if short is None:
        return False
    for seg, g in list(_groups.items()):
        s = scanner.Scan()
        s.view, s.bars = g.view, short.get(seg)
        s.segment, s.items, s.health, s.news, s.lesson, s.panel = seg, g.items, g.health, g.news, g.lesson, unfinished(g.panel, quotes, at)
        s.locks = locks.recent(g.panel, {k: watch.band(k) for k in g.mine})  # finished days only. Today's price is looked at live
        scanner._signals(s, "etf" if seg == "etf" else "equity")
        navs = funds.nav_by_isin() if candle and seg == "etf" else {}
        for symbol in g.mine:
            old, last = _rows.get(symbol, {}), float(g.panel.close[symbol].iloc[-1])
            if split_today(quotes.get(symbol), last):  # its word stands until the history has caught up
                with _lock:
                    _rows[symbol] = old | {"symbol": symbol, "name": g.items[symbol]["name"], "price": quotes[symbol].price, "levels": None, "leaning": ""}
                continue
            votes = ensemble.votes(s.signals, symbol)
            needles = ensemble.gauge(votes)
            sides = {"for": needles["for"], "against": needles["against"], "gauge": needles}
            if candle or not old.get("row"):
                row = scanner._row(s, g.items[symbol], quotes, navs, None)
            else:  # between candles only the votes move
                bull, bear = (float(x[symbol].iloc[-1]) for x in (s.signals.bull, s.signals.bear))
                votes_now = ensemble.split_votes(bull, bear)[0] + old["row"]["news"]["shift"]
                row = old["row"] | {"buy": max(1, min(99, votes_now))}
            with _lock:  # the price thread may end a Buy at any moment
                old, saved = _rows.get(symbol, {}), db.one("SELECT * FROM bot_watch WHERE symbol=?", (symbol,))
                if not saved:
                    continue  # taken off the list a moment ago
                live = quotes and old.get("price")
                _rows[symbol] = old | {"symbol": symbol, "name": row["name"], "segment": seg, "price": live or row["price"], "day": old.get("day", row["day"]) if quotes else row["day"], "row": row, "scan": s, "votes": votes, **sides,
                                       "buy": row["buy"], "leaning": ""}
                call = json.loads(saved["call"]) if saved["call"] else None
                lines = levels(g.panel.close[symbol], call) if call else None
                _rows[symbol].update(levels=lines, shorted=bool(call and call.get("short")))
                if not candle:
                    _rows[symbol]["leaning"] = _lean(row, saved, bool(call), symbol in _yours)
                    continue
                if call:
                    way, price = reached_today(s.bars.frame(symbol), call, lines, at) if day else reached(s.panel, symbol, call, lines)
                    if not way and (100 - row["buy"] if call.get("short") else row["buy"]) < LEAVE:
                        way, price = "votes", row["price"]
                    if way:
                        _change(saved, "COVER" if call.get("short") else "SELL", ending(way, call, lines, price, row["buy"]), price, stamp, tell, over=True, ended=(call, result(call, lines, price)))
                        continue
                now, why = word(row, saved, lines, symbol in _yours, at.date())
                fresh_call = None
                if day and now == "BUY" and not call and quotes and at.hour * 60 + at.minute > LAST_BUY:
                    now, why = "WATCH", "Votes say buy, but it is too late in the day for a new same-day trade"
                if now == "SHORT" and not call and quotes and at.hour * 60 + at.minute > LAST_BUY:
                    now, why = "WATCH", "Votes say sell, but it is too late in the day for a new short sale"
                if now == "SHORT" and not call and quotes:
                    p = row["short"]
                    fresh_call = {"at": stamp, "price": row["price"], "stop": p["stop"], "target": p["target"], "days": 1, "base": last, "day": g.panel.close.index[-1].date().isoformat(), "short": True}
                    _rows[symbol].update(levels={k: fresh_call[k] for k in ("price", "stop", "target")}, shorted=True)
                if now == "BUY" and not call and (quotes or not day):  # a same-day Buy starts only while the market is open
                    p = row["plan"] if day else row["usual"] and row["exact"] or row["plan"]
                    fresh_call = {"at": stamp, "price": row["price"], "stop": p["stop"], "target": p["target"], "days": p["max_days"], "base": last, "day": g.panel.close.index[-1].date().isoformat()}
                    _rows[symbol]["levels"] = {k: fresh_call[k] for k in ("price", "stop", "target")}
                _change(saved, now, why, row["price"], stamp, tell, call=fresh_call)
    board.update(looked=stamp)
    return True


def _lean(row: dict, saved: dict, called: bool, own: bool) -> str:
    """Between candles: the word the votes point to right now, or nothing if it is the same."""
    signal, need = saved["signal"], config.get("min_buy_pct")
    p = row["usual"] and row["exact"] or row["plan"]
    now = signal
    if called or own and signal == "HOLD":
        now = "SELL" if row["buy"] < LEAVE else "HOLD" if row["buy"] < need else signal
    elif signal == "WATCH" and row["buy"] >= need and p and p["ev_pct"] > 0 and not row["trend"].get("erratic") and not row["lock"]["why"]:
        now = "BUY"
    return now if now != signal else ""


def _change(saved: dict, now: str, why: str, price: float, at: float, tell, call: dict | None = None, over: bool = False, ended: tuple[dict, float] | None = None) -> None:
    """Save the word for one share. If it is a new one, write it down and tell the user.
    `ended` is the Buy or short sale that is over now, with its result."""
    symbol, was, known = saved["symbol"], saved["signal"], _rows[saved["symbol"]]
    with db.tx() as c:
        c.execute("UPDATE bot_watch SET signal=?, why=?, since=? WHERE symbol=?", (now, why, at if now != was else saved["since"], symbol))
        if call or over:
            c.execute("UPDATE bot_watch SET call=?, ended=? WHERE symbol=?", (json.dumps(call) if call else None, at if over else 0, symbol))
        if not was or now == was:
            return
        n = c.execute("INSERT INTO bot_log(at,symbol,was,now,price,buy,why,view,gain,short) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (at, symbol, was, now, price, known["row"]["buy"], why, saved["view"], round(ended[1], 3) if ended else None, int(bool(ended and ended[0].get("short"))))).lastrowid
    if over:
        known["levels"] = None
    if now not in ("BUY", "SELL", "SHORT", "COVER"):
        return
    tell(f"Live bot: {symbol} changed from {SAID.get(was, was.title())} to {SAID.get(now, now.title())} at {rupees(price, 2)}", "good" if now in ("BUY", "COVER") else "bad")
    if now == "COVER":
        return
    if config.get("bot_ai") and config.get("ai_enabled"):
        # To the AI a SELL means a same-day short sale. The end of a Buy is not one, and
        # neither is a SELL on a share you own, so it is not told the word for those.
        _ask.append((n, known["row"] | {"action": "SELL" if now == "SHORT" else now, "action_why": why, "owned": over or symbol in _yours}, known["scan"]))


def ask_next() -> bool:
    """Ask the AI about one change of signal. It comments, and never changes anything."""
    if not _ask:
        return False
    n, row, s = _ask.pop(0)
    start = clock.now().replace(hour=0, minute=0, second=0).timestamp()
    if db.one("SELECT COUNT(*) AS n FROM bot_log WHERE at>=? AND ai IS NOT NULL", (start,))["n"] >= ASKS:
        return False
    try:
        text = scanner.opinion(row, s)["summary"]
    except brain.BrainError as exc:
        text = f"No answer: {exc}"
    with db.tx() as c:
        c.execute("UPDATE bot_log SET ai=? WHERE id=?", (text, n))
    return True


# ---------- the fast part: twice a second when prices stream, else every two seconds ----------

def pulse(quotes: dict, at: datetime, tell=lambda text, tone="good": None) -> None:
    """New prices: show them, and end every Buy whose stop or target is reached."""
    for symbol in list(_rows):
        q = quotes.get(symbol)
        if not q:
            continue
        with _lock:
            r = _rows.get(symbol)
            if r is None:
                continue
            r.update(price=q.price, day=100 * (q.price / q.prev_close - 1) if q.prev_close else 0.0, ts=q.ts,
                     locked=locks.now(q, watch.band(symbol)))
            lines = r.get("levels")
            if not lines or not fresh(q, at) or min(lines["stop"], lines["target"]) < q.price < max(lines["stop"], lines["target"]):
                continue
            saved = db.one("SELECT * FROM bot_watch WHERE symbol=?", (symbol,))
            call = json.loads(saved["call"]) if saved and saved["call"] else None
            if call and q.ts > call["at"]:
                short = bool(call.get("short"))
                way = "stop" if (q.price >= lines["stop"] if short else q.price <= lines["stop"]) else "target"
                stuck = f". It is locked at its {'upper' if short else 'lower'} daily limit, so {'it may not be bought back' if short else 'a sale may not go through'} now" if r["locked"] == ("up" if short else "down") else ""
                _change(saved, "COVER" if short else "SELL", ending(way, call, lines, q.price, r["buy"]) + stuck, q.price, q.ts, tell, over=True, ended=(call, result(call, lines, q.price)))
    board.update(at=time.time())


# ---------- running ----------

def pause() -> float:
    """Seconds between prices. Streamed ones cost no requests. Otherwise slower when
    nobody is looking or Upstox's limit is near."""
    if _groups and feeds.streaming(_items()):
        return 0.5
    feed, every = feeds.active(), 2.0 if time.time() - _asked < WATCHED else 5.0
    if feed.name == "upstox":
        room = feed.room()
        every = max(every, 15.0 if room < 250 else 5.0 if room < 700 else 0.0)
    return every


def problem() -> str:
    feed = feeds.active()
    if scanner.mood() != ranges.LONG and feeds.FEEDS["upstox"].ready():
        return "In the Intraday mood the live bot needs today's candles from Upstox. Connect it in Settings, it is free"
    return feed.ready() or ("" if feed.realtime else "The live bot needs live prices. Connect Upstox in Settings, it is free")


def _items() -> list[dict]:
    known = {s: i for g in _groups.values() for s, i in g.items.items() if s in g.mine}
    return [indices.NIFTY, *known.values()]


def _open(quotes: dict, at: datetime) -> bool:
    """In session, and NIFTY has traded today: exchange holidays look like a silent NIFTY."""
    return clock.is_session_time(at) and fresh(quotes.get(INDEX), at)


def follow(stop: threading.Event, tell) -> None:
    """Thread 1: prices."""
    last = 0.0
    while not stop.wait(0.25):
        try:
            if not config.get("bot_on") or not _groups or problem() or not clock.is_session_time() or time.time() - last < pause():
                continue
            last, at = time.time(), clock.now()
            quotes = feeds.quotes(_items(), 1.0)
            board.update(open=_open(quotes, at), error=feeds.last_error)
            if board["open"]:
                pulse(quotes, at, tell)
            else:
                last += 20  # a holiday, or the first seconds of the day
        except Exception as exc:
            log.warning("Live bot, prices: %s", type(exc).__name__)
            board.update(error="Prices did not arrive. Trying again")


def due(seen: tuple, now: tuple) -> bool:
    """May signals change at this look? `now` is (day, candles closed), with -1 while the
    market is not running. The first look always counts, to catch up."""
    return not seen or (now != seen and now[1] >= 1)


def think(stop: threading.Event, tell, owned) -> None:
    """Thread 2: the strategies, once a minute and at every candle close."""
    global _seen, _yours
    minute, wait = None, 0.0
    while not stop.wait(0.5):
        try:
            if not config.get("bot_on") or time.time() < wait:
                continue
            board.update(error=problem())
            names = tuple(sorted(r["symbol"] for r in watching()))
            if board["error"] or not names:
                board.update(stage="")
                wait = time.time() + 2
                continue
            at = clock.now()
            day = clock.last_close_time().date()
            if _ready != (day, names, scanner.mood()):
                prepare(day, lambda text: board.update(stage=text))
                board.update(stage="Running the strategies")
                minute, _seen = None, ()
            this = (at.date(), at.hour, at.minute)
            if this == minute or (minute and at.second < 2):
                continue
            session = clock.is_session_time(at) or (at.weekday() < 5 and 0 <= (at.hour * 60 + at.minute) - 930 < 3)
            if not session and _seen:  # nothing moves until the next day
                board.update(open=False)
                wait = time.time() + 5
                continue
            every = {i["symbol"]: i for g in _groups.values() for i in g.items.values()}
            quotes = feeds.quotes([indices.NIFTY, *every.values()], 20) if session else {}
            running = session and fresh(quotes.get(INDEX), at)
            if not running and _seen:  # an exchange holiday, or no trade yet
                board.update(open=False)
                minute = this
                continue
            now = (at.date(), closed(at) if running else -1)
            candle = due(_seen, now)
            if candle:
                try:
                    _yours = set(owned())
                except Exception as exc:  # Zerodha may be signed out: keep what we knew
                    log.warning("Live bot, holdings: %s", type(exc).__name__)
            minute = this
            if not look(quotes if running else {}, at, candle, tell):
                board.update(stage="Waiting for the newest 15-minute candle", open=running)
                continue
            _seen = now
            board.update(stage="", open=running and now[1] < 25)
        except Exception as exc:
            log.warning("Live bot, strategies: %s", type(exc).__name__, exc_info=True)
            board.update(stage="", error="The strategies could not run. Trying again in a minute")
            wait = time.time() + 60


def talk(stop: threading.Event) -> None:
    """Thread 3: the AI, which may take a minute to answer."""
    while not stop.wait(1.0):
        try:
            if config.get("bot_on"):
                ask_next()
        except Exception as exc:
            log.warning("Live bot, AI: %s", type(exc).__name__)


def start(stop: threading.Event, tell, owned) -> None:
    for work, args in ((follow, (stop, tell)), (think, (stop, tell, owned)), (talk, (stop,))):
        threading.Thread(target=work, args=args, daemon=True).start()


def next_candle(at: datetime) -> str:
    k = closed(at) + 1
    return (datetime(at.year, at.month, at.day, 9, 15) + timedelta(minutes=CANDLE * k)).strftime("%H:%M") if clock.is_session_time(at) else ""


def view() -> dict:
    """Everything the page shows."""
    global _asked
    _asked, at, out = time.time(), clock.now(), []
    for w in watching():
        r = _rows.get(w["symbol"], {})
        out.append({"symbol": w["symbol"], **{k: w[k] for k in ("signal", "since", "why")}, **{k: r.get(k) for k in ("name", "price", "day", "ts", "locked", "buy", "for", "against", "gauge", "leaning", "levels", "shorted")}})
    midnight = at.replace(hour=0, minute=0, second=0).timestamp()
    return {"view": scanner.mood(), "on": config.get("bot_on"), "ai": config.get("bot_ai"), "open": board["open"] and clock.is_session_time(at), "stage": board["stage"], "error": problem() or board["error"], "at": board["at"], "looked": board["looked"],
            "every": pause(), "next": next_candle(at), "most": MOST, "asks": ASKS, "rows": out,
            "ended": [dict(x) for x in db.rows("SELECT short, COUNT(*) AS n, AVG(gain) AS mean, SUM(gain>0) AS up FROM bot_log WHERE gain IS NOT NULL AND view=? GROUP BY short", (scanner.mood(),))],
            "changes": db.one("SELECT COUNT(*) AS n FROM bot_log WHERE at>=?", (midnight,))["n"], "log": db.rows("SELECT * FROM bot_log ORDER BY id DESC LIMIT 60")}


def strategies(symbol: str) -> list[dict]:
    """How each of the 20 strategies votes on one share right now."""
    return (_rows.get(symbol) or {}).get("votes") or []

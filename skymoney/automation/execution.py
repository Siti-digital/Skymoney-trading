"""The morning: check every approved trade again, then send it, once.

A trade is sent only while all of this is true:
  - you approved exactly this version, and it has not expired
  - NSE is open, and NIFTY has traded today
  - the price is inside the range you approved, and the order book looks normal
  - the account still has the cash or the shares, and a free place
  - for real money: POWER is on, Zerodha is signed in, prices are live, and
    `allow` was switched on after that. The switch is only kept in memory, so it is
    off after every start.
Otherwise the trade waits, and says why. Real orders go through broker/guard.py, whose
own limits still apply. An unclear answer is looked up and never sent a second time.

Short sales, funds, bonds, penny stocks and new arrivals never reach real money here. That is
asked when a trade is suggested, when it is looked at, and once more before it is sent.

A same-day trade is also sold here: at its target, or at 3:10 pm. Its stop loss waits at
Zerodha from the start, so it holds even when Skymoney is closed. Selling needs the same
switch as buying. When that is off, you are told to sell it yourself.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta

from .. import bot, clock, config, db, holding
from ..analysis import locks, plan, trailing
from ..broker import guard, kite, paper
from ..data import feeds, indices, universe, watch
from ..microstructure import features, recorder
from ..money import rupees
from . import accounts, market_days, proposals, store

log = logging.getLogger("skymoney")
MONEY = {"test": "TEST", "power": "Real"}
_allowed = -1  # the turn of POWER for which real orders were allowed
_rest: dict[str, float] = {}  # trades to leave alone until then, after a check that costs requests
_seen: dict[str, tuple[float, dict]] = {}  # the order book at the last look
_asked = 0.0
SELL_AT = "15:10"  # same-day trades are sold from here on, before Zerodha does it for a fee
TRIES = 3  # sales sent for one same-day trade before it is left to you
_one = threading.Lock()  # the clock and the button on the page never check trades at the same time


# ---------- the switch for real money ----------

def allow(on: bool) -> None:
    global _allowed
    if not on:
        _allowed = -1
        store.note("real orders off")
        return
    if not guard.power_on():
        raise guard.GuardError("Switch POWER on first")
    if guard.halted():
        raise guard.GuardError("Trading is halted. Switch POWER off and on again first")
    if not feeds.active().realtime:
        raise guard.GuardError("Real automatic orders need live prices. Connect Upstox in Settings, it is free")
    kite.funds()  # the sign-in must work now, not only have worked once
    _allowed = guard.turn
    store.note("real orders on")


def allowed() -> bool:
    return guard.power_on() and not guard.halted() and _allowed == guard.turn


def real_problem() -> str:
    """What stands between an approved real trade and Zerodha, or ""."""
    if not kite.connected():
        return "Zerodha is not signed in today"
    if not guard.power_on():
        return "POWER is off"
    if guard.halted():
        return "Trading is halted"
    if not allowed():
        return "'Allow real orders' is off"
    if not feeds.active().realtime:
        return "Real trades need live prices. Connect Upstox in Settings"
    return ""


# ---------- one approved trade ----------

def _skip(p: dict, text: str, tell) -> None:
    store.mark(p["id"], "skipped", text)
    tell(f"{MONEY[p['mode']]}: {p['symbol']} was not {proposals.verb(p)}", text, "warn")


def _wait(p: dict, text: str, seconds: float = 0) -> None:
    store.why(p["id"], text)
    if seconds:
        _rest[p["id"]] = time.monotonic() + seconds


def _money(x: float) -> str:
    return rupees(x, 2)


def look(p: dict, lookup, tell) -> bool:
    """One look at one approved trade. True once it has been sent."""
    b, buy, real, symbol = p["body"], p["side"] == "BUY", p["mode"] == "power", p["symbol"]
    short = bool(b.get("short"))
    if time.monotonic() < _rest.get(p["id"], 0):
        return False
    if p["approved_seal"] != store.seal(p):
        _skip(p, "It does not match what you approved, so it was not sent", tell)
        return False
    if p["mode"] not in proposals.modes():
        _wait(p, f"The automation is not set to trade in {'POWER' if real else 'TEST'} mode")
        return False
    if real and (why := real_problem()):
        _wait(p, why)
        return False
    item = lookup(symbol)
    if not item:
        _skip(p, "It is not trading on NSE today", tell)
        return False
    if real and (why := proposals.real_no(b, min(b["price"], b["entry_low"] or b["price"]))):
        _skip(p, why, tell)
        return False
    if item["kind"] in ("mf", "bond"):
        return _look_income(p, item, lookup, tell)
    if proposals.is_day(b) and not watch.of(symbol, item.get("series", "EQ"))["same_day"]:
        _skip(p, "It may not be bought and sold on the same day any more", tell)
        return False
    recorder.want(symbol)
    book, q = feeds.active().realtime, feeds.quotes([item], 3.0).get(symbol)
    if not q or not bot.fresh(q, clock.now()):
        _wait(p, "Waiting for its first price of the day")
        return False
    whole = book and not features.problem(q, time.time())
    price = (q.asks[0][0] if buy else q.bids[0][0]) if whole else q.price
    if real and (why := proposals.real_no(b, min(price, q.price))):  # the price may have fallen below the line since
        _skip(p, why, tell)
        return False
    if short and max(price, q.price) >= b["stop"]:
        _skip(p, f"The price rose to {_money(q.price)}, at or above the planned stop loss of {_money(b['stop'])}", tell)
        return False
    if short and min(price, q.price) <= b["target"]:
        _skip(p, f"The price is already at the target of {_money(b['target'])}", tell)
        return False
    if buy and min(price, q.price) <= b["stop"]:
        _skip(p, f"The price fell to {_money(q.price)}, at or below the planned stop loss of {_money(b['stop'])}", tell)
        return False
    if buy and max(price, q.price) >= b["target"]:
        _skip(p, f"The price is already at the target of {_money(b['target'])}", tell)
        return False
    if shut := locks.now(q, watch.band(symbol)):
        if buy or short or shut == "down":
            _wait(p, f"It is locked at its {'lower' if shut == 'down' else 'upper'} daily limit, so {'it is not sold short' if short else 'it is not bought' if buy else 'hardly anybody buys it'}")
            return False
    if price < b["entry_low"] or (buy or short) and price > b["entry_high"]:
        _wait(p, f"The price, {_money(price)}, is {'below' if price < b['entry_low'] else 'above'} the range you approved")
        return False
    limit = min(b["entry_high"], plan.tick(price * 1.002, down=False)) if buy else max(b["entry_low"], plan.tick(price * 0.998))
    if book:
        before = _seen.get(symbol)
        ok, why = features.ready(q, p["side"], b["qty"], limit, time.time(), recorder.usual(symbol), before[1] if before and time.monotonic() - before[0] < 60 else None, config.get("auto_max_spread"))
        if whole:
            _seen[symbol] = (time.monotonic(), features.measure(q))
        if not ok:
            _wait(p, why)
            return False
        if before is None:  # one picture cannot show a jump
            _wait(p, "Watching the order book for a moment")
            return False
    try:
        acct = accounts.read(p["mode"], lookup)
    except kite.KiteError as exc:
        _wait(p, f"Zerodha did not answer: {exc}", 60)
        return False
    held = {h["symbol"]: h for h in acct["held"]}
    if symbol in acct["waiting"]:
        _wait(p, "Another order for it is still open", 30)
        return False
    if buy or short:
        if not _room_for(p, acct, held, b["qty"] * limit, tell):
            return False
    elif symbol not in held or held[symbol]["sellable"] < b["qty"]:
        _skip(p, "You no longer hold that many shares", tell)
        return False
    if whole:
        m = features.measure(q)
        store.note("order book", p["id"], mid=round(m["mid"], 4), spread_bps=round(m["spread_bps"], 1), limit=limit)
    return (_send_real if real else _send_test)(p, item, limit, q, tell)


def _room_for(p: dict, acct: dict, held: dict, value: float, tell) -> bool:
    """Whether the account still has the money and a free place. A short sale needs its full
    value set aside, as if it were bought."""
    started = any(x["mode"] == p["mode"] and (x["side"] == "BUY" or x["body"].get("short")) and x["sent"] for x in store.plans(p["session"]))
    if p["symbol"] in held:
        _skip(p, "You hold it now, so it is not sold short" if p["body"].get("short") else "You already hold it now", tell)
    elif p["symbol"] in acct["day"]:
        _skip(p, "It is already in a same-day trade", tell)
    elif len(set(held) | set(acct["waiting"]) | set(acct["day"])) >= config.get("max_open_positions"):
        _wait(p, f"You are at your limit of {config.get('max_open_positions')} positions", 60)
    elif acct["cash"] < proposals.LEAST_CASH and not started:
        _wait(p, f"Cash is {_money(acct['cash'])}, below the {rupees(proposals.LEAST_CASH)} the automation needs", 60)
    elif value * 1.003 > acct["cash"]:
        _wait(p, f"Not enough cash: {_money(acct['cash'])} for an order of {_money(value)}", 60)
    else:
        return True
    return False


def _look_income(p: dict, item: dict, lookup, tell) -> bool:
    """A bond or a fund, with TEST money only. It has one official price a day, and gets the next one."""
    b = p["body"]
    if p["mode"] != "test":  # already refused above. Never let this path reach a broker
        return False
    acct = accounts.read("test", lookup)
    if p["symbol"] in acct["waiting"]:
        _wait(p, "Another order for it is still open", 30)
        return False
    if not _room_for(p, acct, {h["symbol"]: h for h in acct["held"]}, b["qty"] * item["close"] * 1.02, tell) or not store.claim(p["id"]):
        return False
    try:
        out = paper.place(item, "BUY", b["qty"], "MARKET", None, "CNC", None, None, None)
    except paper.OrderError as exc:
        store.mark(p["id"], "failed", str(exc))
        tell(f"TEST: {p['symbol']} was not sent", str(exc), "bad")
        return False
    store.mark(p["id"], "sent", "Order placed. It is filled at the next official price, after the market closes", order_id=str(out["id"]))
    return True


def _why(b: dict) -> dict | None:
    return holding.clean({"period": b["period"], "advised": b["period"], "p_target": b.get("p_target")}) if b["period"] else None


def _send_test(p: dict, item: dict, limit: float, q, tell) -> bool:
    b = p["body"]
    if not store.claim(p["id"]):
        return False
    try:
        out = paper.place(item, p["side"], b["qty"], "LIMIT", limit, b.get("product", "CNC"), b["stop"], b["target"], _why(b), short=bool(b.get("short")),
                          trail=config.get("trail_day" if b.get("product") == "MIS" else "trail_long"),
                          closing=p["side"] == "BUY" and b.get("product") != "MIS" and trailing.line(limit, b["stop"], config.get("closing_line")) is not None and universe.swings(p["symbol"]))
    except paper.OrderError as exc:
        store.mark(p["id"], "failed", str(exc))
        tell(f"TEST: {p['symbol']} was not sent", str(exc), "bad")
        return False
    store.mark(p["id"], "sent", f"Order placed at {_money(limit)} or better", order_id=str(out["id"]))
    return True


def _send_real(p: dict, item: dict, limit: float, q, tell) -> bool:
    b = p["body"]
    if why := proposals.real_no(b, min(q.price, limit)):  # the last look before anything can reach Zerodha
        _skip(p, why, tell)
        return False
    try:
        t = guard.prepare(item, p["side"], b["qty"], "LIMIT", limit, b.get("product", "CNC"), b["stop"], b["target"], q, _why(b), auto=True)
    except (guard.GuardError, kite.KiteError) as exc:  # nothing has been sent
        _wait(p, str(exc), 60)
        return False
    if t["amo"] or not allowed() or not store.claim(p["id"], t["tag"]):  # the market, the switch or the approval may have changed meanwhile
        return False
    try:
        out = guard.confirm(t["ticket"])
    except guard.Unsure as exc:
        store.mark(p["id"], "unsure", str(exc))
        tell(f"Real: is {p['symbol']} ordered?", "Zerodha gave no clear answer. Skymoney is looking for the order and will not send it again. Check in Kite too", "bad")
        return False
    except guard.GuardError as exc:
        text = "CDSL needs your approval before these shares can be sold. Sell them yourself from the portfolio page" if exc.url else str(exc)
        store.mark(p["id"], "failed", text)
        tell(f"Real: {p['symbol']} was not sent", text, "bad")
        return False
    except Exception as exc:  # it may have been sent
        log.exception("Automation, real order")
        store.mark(p["id"], "unsure", type(exc).__name__)
        tell(f"Real: is {p['symbol']} ordered?", "Something went wrong while sending. Check in Kite. Skymoney will not send it again", "bad")
        return False
    store.mark(p["id"], "sent", f"Order placed at {_money(limit)} or better", order_id=out["order_id"])
    tell(f"Real order sent: {p['side'].lower()} {b['qty']} {p['symbol']}", f"At {_money(limit)} or better", "info")
    return True


# ---------- following what was sent ----------

def _finish(p: dict, filled: float, fill: float, tell, short_of: str = "") -> None:
    mid = next((h["detail"].get("mid") for h in reversed(store.history(p["id"])) if h["event"] == "order book"), None)
    cost = recorder.cost(p["side"], fill, mid) if mid else None
    text = f"{'Bought' if p['side'] == 'BUY' else 'Sold short' if p['body'].get('short') else 'Sold'} {filled:g} at {_money(fill)}" + (f". {short_of}" if short_of else "")
    if cost is not None:
        text += f". That is {abs(cost) / 100:.2f}% {'worse' if cost > 0 else 'better'} than the middle price just before"
        store.note("cost of the fill", p["id"], bps=cost)
    store.mark(p["id"], "done", text, filled=filled, fill=fill)
    tell(f"{MONEY[p['mode']]}: {p['symbol']}", text + (("" if p["mode"] != "power" or p["side"] != "BUY" else f". Its stop loss is being placed. Skymoney sells it at the target or at {SELL_AT}, so keep it open" if proposals.is_day(p["body"]) else ". Its stop loss and target are being placed")), "good")


def recover(tell) -> None:
    """After a start: trades that were being sent when the program ended."""
    for p in store.plans(None, "sending"):
        if p["mode"] == "power":
            store.mark(p["id"], "unsure", "Skymoney closed while sending it")
            continue
        o = db.one("SELECT id FROM orders WHERE symbol=? AND side=? AND placed>=? ORDER BY id LIMIT 1", (p["symbol"], p["side"], p["sent"]))
        store.mark(p["id"], "sent", "Order placed", order_id=str(o["id"])) if o else _skip(p, "Skymoney closed just before sending it", tell)


def follow(lookup, tell, last_call: bool) -> None:
    """See what became of the orders. `last_call`: the time for entries is over, so cancel what did not fill."""
    global _asked
    busy = store.plans(None, "sent", "unsure")
    for p in [p for p in busy if p["mode"] == "test"]:
        _guarded(_follow_test, p, tell, last_call)
    real = [p for p in busy if p["mode"] == "power"]
    if real and kite.connected() and time.monotonic() - _asked > (10 if clock.is_session_time() else 60):
        _asked = time.monotonic()
        book = kite.orders()
        for p in real:
            _guarded(_follow_real, p, book, lookup, tell, last_call)


def _guarded(work, p: dict, *args) -> None:
    """One trade that cannot be followed must not hide the others."""
    try:
        work(p, *args)
    except Exception as exc:
        log.warning("Automation, following %s: %s", p["symbol"], type(exc).__name__)


def _over(p: dict, last_call: bool) -> bool:
    return last_call or time.time() >= p["expires"]


def _follow_test(p: dict, tell, last_call: bool) -> None:
    o = db.one("SELECT * FROM orders WHERE id=?", (int(p["order_id"] or 0),))
    if not o:
        store.mark(p["id"], "failed", "The TEST account was reset")
    elif o["status"] == "FILLED":
        _finish(p, o["qty"], o["fill"], tell)
    elif o["status"] != "PENDING":
        _skip(p, o["note"], tell)
    elif _over(p, last_call) and o["kind"] not in ("mf", "bond"):  # those are filled after the close
        try:
            paper.cancel(o["id"])
        except paper.OrderError:  # it filled this very moment: the next look sees that
            return
        _skip(p, "The order did not fill before the time for entries was over", tell)


def _follow_real(p: dict, book: list[dict], lookup, tell, last_call: bool) -> None:
    o = next((x for x in book if p["order_id"] and str(x["order_id"]) == p["order_id"] or p["tag"] and x.get("tag") == p["tag"]), None)
    if o is None:
        if date.fromisoformat(p["session"]) < clock.now().date():  # the order book only shows today
            held = {h["symbol"] for h in accounts.read("power", lookup)["held"]}
            there = (p["symbol"] in held) == (p["side"] == "BUY")
            store.mark(p["id"], "done" if there else "failed", "Skymoney was closed when this order ended. Your account shows it went through" if there else "Skymoney was closed when this order ended, and your account does not show it. Check in Kite")
        elif p["status"] == "unsure" and time.time() - p["sent"] > 300:
            store.mark(p["id"], "failed", "It never reached Zerodha, so nothing was traded")
            tell(f"Real: {p['symbol']} was not ordered", "The unclear order is not in Zerodha's order book, so nothing was traded", "warn")
        return
    if p["status"] == "unsure":
        store.mark(p["id"], "sent", "The unclear order did reach Zerodha", order_id=str(o["order_id"]))
        tell(f"Real: {p['symbol']} was ordered", "The unclear order did reach Zerodha. Skymoney is following it", "info")
        return
    filled, fill = int(o["filled_quantity"] or 0), float(o["average_price"] or 0)
    if o["status"] in guard.FINAL:
        if filled:
            _finish(p, filled, fill, tell, "" if filled >= p["body"]["qty"] else f"The other {p['body']['qty'] - filled} did not fill")
        else:
            _skip(p, f"Zerodha: {o['status_message'] or o['status'].lower()}" if o["status"] == "REJECTED" else "The order did not fill before the time for entries was over", tell)
    elif _over(p, last_call):
        guard.cancel(str(o["order_id"]))  # the next look then sees how much had filled


# ---------- selling same-day trades ----------

def close_day(lookup, tell, at) -> None:
    """Every same-day trade of today: end it when it is time, and write down how it ended. One
    that was locked at its daily limit can last longer in the TEST account, so those are followed for some days."""
    today, since = at.date().isoformat(), (at.date() - timedelta(days=10)).isoformat()
    for p in store.plans(None, "done"):
        if (p["side"] == "BUY" or p["body"].get("short")) and proposals.is_day(p["body"]) and (p["session"] == today or p["mode"] == "test" and p["session"] > since):
            _guarded(_close_test if p["mode"] == "test" else _close_real, p, lookup, tell, at)


def _closed(p: dict, text: str, tell, good: bool | None = None) -> None:
    store.mark(p["id"], "closed", f"{p['note']}. {text}"[:500])
    tell(f"{MONEY[p['mode']]}: the same-day trade in {p['symbol']} is over", text, "info" if good is None else "good" if good else "warn")


def _close_test(p: dict, lookup, tell, at) -> None:
    """The TEST account closes it by itself at the stop, the target or 3:15 pm."""
    way = "BUY" if p["body"].get("short") else "SELL"
    if db.one("SELECT 1 AS x FROM positions WHERE symbol=? AND product='MIS'", (p["symbol"],)):
        return
    sold = db.one("SELECT SUM(qty) AS n, SUM(qty*fill) AS v, SUM(pnl) AS pnl, MAX(note) AS note FROM orders WHERE symbol=? AND side=? AND product='MIS' AND status='FILLED' AND id>?", (p["symbol"], way, int(p["order_id"] or 0)))
    if sold["n"]:
        _closed(p, f"{'Bought back' if way == 'BUY' else 'Sold'} {sold['n']:g} at {_money(sold['v'] / sold['n'])}: {sold['note'].lower()}. Result after costs {_money(sold['pnl'])}", tell, sold["pnl"] > 0)
    elif db.one("SELECT 1 AS x FROM positions WHERE symbol=?", (p["symbol"],)):
        _closed(p, "You converted it to longterm, so it is now one of your holdings", tell)
    else:
        _closed(p, "The TEST account was reset", tell)


def _close_real(p: dict, lookup, tell, at) -> None:
    item = lookup(p["symbol"])
    if not item or time.monotonic() < _rest.get(p["id"], 0) or not kite.connected():
        return
    q, late = feeds.quotes([item], 3.0).get(p["symbol"]), at >= market_days.at(at.date(), SELL_AT)
    hit = bot.fresh(q, at) and q.price >= p["body"]["target"]
    _rest[p["id"]] = time.monotonic() + (5 if hit or late else 30)
    symbol, book = kite.trading_symbol(item), kite.orders()  # orders before the position, as everywhere
    held = kite.intraday().get(symbol)
    if held is None:  # Zerodha does not show it yet
        return
    bought = next((i for i, o in enumerate(book) if str(o["order_id"]) == str(p["order_id"])), -1)
    fills = [o for o in book[bought + 1:] if o["tradingsymbol"] == symbol and o["product"] == "MIS" and o["transaction_type"] == "SELL" and int(o["filled_quantity"] or 0)]
    n = sum(int(o["filled_quantity"]) for o in fills)
    left = min(held, int(p["filled"] or 0) - n)  # shares of it that you bought yourself today are yours to sell
    if left <= 0:
        at_price = sum(int(o["filled_quantity"]) * float(o["average_price"] or 0) for o in fills) / n if n else 0
        return _closed(p, f"Sold {n} at {_money(at_price)}, {100 * (at_price / p['fill'] - 1):+.2f}% before costs" if n and p["fill"] else "The position is closed", tell, at_price > p["fill"] if n else None)
    if not hit and not late or not clock.is_session_time(at):
        return
    # Told to do it yourself at the target, it is still tried once more when the day ends.
    said = [h for h in store.history(p["id"]) if h["event"] in ("selling", "sell it yourself") and (h["detail"].get("late") == late or h["detail"].get("final"))]
    if any(h["event"] == "sell it yourself" for h in said):
        return
    if said and time.time() - said[-1]["at"] < 20:  # give the last one a moment
        return

    def yours(why: str, final: bool = False) -> None:
        store.note("sell it yourself", p["id"], why=why, late=late, final=final)
        tell(f"Real: sell {p['symbol']} yourself now", f"{why}. You still hold {left} for the same day. Sell them in Kite before 3:15 pm, or Zerodha closes them for a fee", "bad")
    if not allowed():
        return yours(real_problem() or "'Allow real orders' is off")
    if len(said) >= TRIES:
        return yours("Skymoney's sale did not go through")
    if not q or not bot.fresh(q, at):
        return yours("There is no live price") if late and at >= market_days.at(at.date(), "15:13") else None
    waiting = [o for o in book if o["tradingsymbol"] == symbol and o["product"] == "MIS" and o["transaction_type"] == "SELL" and o["order_type"] not in guard.STOPS and o["status"] not in guard.FINAL]
    if waiting:  # an earlier sale has not filled: take it back, and the next look sends a new one
        for o in waiting:
            if o.get("tag") == guard.EXIT_TAG:
                guard.cancel(str(o["order_id"]))
        return
    limit = max(plan.tick(q.price * 0.99, down=False), q.lower or 0.0)  # it sells to the best buyers, down to 1% lower
    try:
        t = guard.prepare(item, "SELL", left, "LIMIT", limit, "MIS", None, None, q, auto=True)
        store.note("selling", p["id"], qty=t["qty"], limit=limit, why="target" if hit else "time", late=late)  # written down first, so that a crash cannot repeat it blindly
        guard.confirm(t["ticket"])
    except guard.Unsure:
        yours("Zerodha gave no clear answer to the sale. Look in Kite first whether it is there", final=True)
    except (guard.GuardError, kite.KiteError) as exc:
        log.warning("Automation, closing %s: %s", p["symbol"], type(exc).__name__)
        if len(said) + 1 >= TRIES:
            yours(str(exc))
        else:
            store.note("selling", p["id"], failed=str(exc)[:200], late=late)


def pass_over(lookup, tell, at) -> int:
    """One look at every approved trade of today. Returns how many were sent."""
    today = at.date()
    if not market_days.is_session(today) or not market_days.at(today, config.get("auto_enter")) <= at < market_days.at(today, config.get("auto_until")):
        return 0
    with _one:
        return _pass(today, lookup, tell, at)


def _pass(today: date, lookup, tell, at) -> int:
    sent, todo = 0, store.plans(today.isoformat(), "approved")
    if not todo:
        return 0
    if not bot._open(feeds.quotes([indices.NIFTY], 5.0 if feeds.active().realtime else 60.0), at):
        for p in todo:
            store.why(p["id"], "NIFTY has not traded today, so the market looks closed")
        return 0
    for p in sorted(todo, key=lambda p: p["side"] == "BUY"):  # sales first: they free money and places
        try:
            sent += look(p, lookup, tell)
        except Exception as exc:
            log.warning("Automation, %s: %s", p["symbol"], type(exc).__name__, exc_info=True)
            if store.get(p["id"])["status"] == "approved":
                _wait(p, "A check could not be finished. Trying again", 60)
    return sent

"""The gate in front of real money.

Every POWER order needs two steps: `prepare` checks it and returns a ticket that
describes exactly what will happen, and `confirm` spends that ticket once, within
a minute. No other code path reaches Zerodha's order endpoints. A ticket is confirmed
by you on the screen, or by automation/execution.py for a trade you approved one by
one, while its own real-money switch is on. The AI and the scans can do neither.

Intraday positions are watched rather than trusted: every few seconds the open
quantity is compared with the orders waiting to close it, and anything that could
open a new position by itself is cut down or cancelled.
"""

from __future__ import annotations

import json
import math
import secrets
import threading
import time

from .. import clock, config, db, edition
from ..analysis.plan import tick
from ..money import rupees
from . import kite
from .costs import charges

TICKET_LIFE = 60
_lock = threading.Lock()
_tickets: dict[str, dict] = {}
_power = False
_halted = False
turn = 0  # changes whenever POWER is switched, so that nothing allowed before still counts after
_protecting = threading.Lock()
_first_pass = True
_misses: dict[str, int] = {}  # what went wrong on consecutive passes, so that one hiccup is not shouted
STOP_TAG, EXIT_TAG = "skymoneysl", "skymoneyexit"
STOPS = ("SL", "SL-M")
ROOM, NARROW_ROOM = 0.03, 0.01  # how far past the stop a sale may still fill
alarms: dict[str, str] = {}  # exits that fired and did not sell, shown until that is put right
_doubts: set[str] = set()  # exits that were still waiting to fill at the last look
_quiet: set[str] = set()  # alarms the user has read and closed
_looked = 0.0
FINAL = ("COMPLETE", "CANCELLED", "CANCELLED AMO", "REJECTED")


class GuardError(Exception):
    def __init__(self, message: str, url: str = ""):
        super().__init__(message)
        self.url = url


class Unsure(GuardError):
    """The order may or may not have reached Zerodha. It must never simply be sent again."""


def power_on() -> bool:
    return _power


def halted() -> bool:
    return _halted


def set_power(on: bool, phrase: str = "") -> None:
    """The app always starts in TEST. Turning POWER on takes a typed word."""
    global _power, _halted, turn
    if on:
        if edition.TEST_ONLY:
            raise GuardError(edition.WHY)
        if phrase != "POWER":
            raise GuardError("Type POWER to switch on real trading")
        if not kite.connected():
            raise GuardError("Connect Zerodha in Settings first")
        kite.funds()  # proves the session works before we claim it does
        _halted = False
    with _lock:
        _power = on
        turn += 1
        _tickets.clear()
    db.log_live("mode", {"power": on})


def halt() -> dict:
    """Kill switch: stop new orders and cancel everything still open. Existing
    holdings and their GTT stop losses are left in place on purpose."""
    global _halted
    with _lock:
        _halted = True
        _tickets.clear()
    cancelled, failed = 0, 0
    book = kite.orders()
    try:
        short = {s for s, qty in kite.intraday().items() if qty < 0}
    except kite.KiteError:
        short = None  # unknown, so keep every stop order
    for o in book:
        if o["status"] not in FINAL:
            # A stop order protecting an open position must survive, also one placed
            # by hand in Kite. For a short sale that is a buy order.
            if o["order_type"] in STOPS and (o["transaction_type"] == "SELL" or o.get("tag") == STOP_TAG or short is None or o["tradingsymbol"] in short):
                continue
            try:
                kite.cancel_order(o["variety"], str(o["order_id"]))
                cancelled += 1
            except kite.KiteError:
                failed += 1
    db.log_live("halt", {"cancelled": cancelled, "failed": failed})
    return {"cancelled": cancelled, "failed": failed}


def _require_power(closing: bool) -> None:
    if not _power:
        raise GuardError("POWER mode is off")
    if _halted and not closing:  # a halt must never trap you in a position
        raise GuardError("Trading is halted. Switch POWER off and on again to resume")


def _today_orders() -> int:
    start = clock.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return db.one("SELECT COUNT(*) AS n FROM live_log WHERE event='order' AND at>=?", (start,))["n"]


def _left(o: dict) -> int:
    return int(o["quantity"] or 0) - int(o["filled_quantity"] or 0)


def _waiting(book: list[dict], symbol: str) -> list[dict]:
    """Intraday orders for this share that can still fill."""
    return [o for o in book if o["tradingsymbol"] == symbol and o["product"] == "MIS" and o["exchange"] == "NSE" and o["status"] not in FINAL]


def _closable(symbol: str, side: str) -> tuple[int, int]:
    """Open intraday shares that `side` closes, and how many no other waiting order is closing yet.
    Stop orders do not count: they are cut to fit once the position shrinks."""
    book, qty = kite.orders(), kite.intraday().get(symbol, 0)  # orders first: a fill in between then only makes this smaller
    owed = max(0, -qty if side == "BUY" else qty)
    return owed, max(0, owed - sum(_left(o) for o in _waiting(book, symbol) if o["transaction_type"] == side and o["order_type"] not in STOPS))


def _check_entry(value: float) -> None:
    """Limits on opening a position. Closing one is never limited."""
    if value > config.get("power_max_order"):
        raise GuardError(f"Order value {rupees(value)} is above your limit of {rupees(config.get('power_max_order'))} (Settings)")
    if _today_orders() >= config.get("power_max_daily_orders"):
        raise GuardError("You have reached your daily order limit (Settings)")
    if kite.day_pnl() <= -config.get("power_max_daily_loss"):
        raise GuardError("You have reached your daily loss limit. No new positions today")
    cash = kite.funds()["available"]
    if value * 1.003 > cash:
        raise GuardError(f"Not enough funds: {rupees(cash)} available")


def prepare(item: dict, side: str, qty: int, order_type: str, limit: float | None, product: str, stop: float | None, target: float | None,
            quote, plan: dict | None = None, short: bool = False, auto: bool = False) -> dict:
    """`short` sells shares you do not own, for the same day only. Buying a share that
    is sold short always buys it back, whatever product the screen asked for. `auto`
    is the automation asking: its ticket leaves the one on your screen alone."""
    _require_power(not short)  # a buy may be closing a short: that is checked again below
    if item["kind"] == "mf":
        raise GuardError("Zerodha's API cannot buy mutual funds. Use Coin for this one")
    if side not in ("BUY", "SELL") or order_type not in ("MARKET", "LIMIT") or product not in ("CNC", "MIS"):
        raise GuardError("Unsupported order type")
    if isinstance(qty, bool) or not isinstance(qty, int) or not 0 < qty <= 10_000_000:
        raise GuardError("Quantity must be a whole number above zero")
    symbol = kite.trading_symbol(item)
    inst = kite.instruments().get(symbol)
    if not inst:
        raise GuardError(f"{symbol} is not in today's NSE instrument list")
    if qty % inst["lot"]:
        raise GuardError(f"This trades in lots of {inst['lot']}")
    session = clock.is_session_time()
    live = quote is not None and time.time() - quote.ts < (90 if session else 4 * 86400)
    if order_type == "MARKET" and not (session and live):
        raise GuardError("Market orders need the market open and a live price. Use a limit order instead")
    if quote is None:
        raise GuardError("No current price for this stock, so the order cannot be checked")
    ref = quote.price
    if order_type == "LIMIT":
        if not limit or not math.isfinite(limit) or abs(limit / ref - 1) > 0.10:
            raise GuardError("Limit price is more than 10% away from the last price")
        limit = tick(limit, down=side == "BUY", size=inst["tick"])
    price = limit if order_type == "LIMIT" else ref
    value = price * qty
    upper, lower = (quote.upper, quote.lower) if session else (0, 0)  # today's circuit limits, 0 when unknown
    owed, free = _closable(symbol, "BUY") if side == "BUY" else (0, 0)
    cover = owed > 0
    if cover:
        product = "MIS"
        if qty > free:
            raise GuardError(f"You sold {owed} of these short. Buy back up to that many" if free == owed else
                             f"Orders already waiting buy back {owed - free} of the {owed} you sold short. Cancel them first, or buy back up to {free}")
        stop = target = None
    elif short:
        if side != "SELL" or product != "MIS" or item["kind"] not in ("equity", "etf") or item.get("series", "EQ") != "EQ":
            raise GuardError("Only ordinary shares and ETFs can be sold short, and only for the same day")
        if not session or clock.now().time() >= clock.INTRADAY_EXIT:
            raise GuardError("A short sale must open and close on the same day: place it between 9:15 am and 3:15 pm")
        if any(h["tradingsymbol"] == symbol for h in kite.holdings()) or any(p["tradingsymbol"] == symbol for p in kite.positions()):
            raise GuardError("You already hold this. Close that position before selling it short")
        if any(o["tradingsymbol"] == symbol and o["status"] not in FINAL for o in kite.orders()):
            raise GuardError("Another order for this is still waiting. Cancel it first")
        _check_entry(value)
        if stop is None or not math.isfinite(stop) or not max(price, ref) < stop <= 1.2 * price:
            raise GuardError("Every short sale needs a stop loss above the price, within 20%")
        if upper and stop >= upper:
            raise GuardError(f"The stop loss must be below {upper:,.2f}, the highest price allowed today, or Zerodha refuses it")
        if target is None or not math.isfinite(target) or not 0 < target < price:
            raise GuardError("Every short sale needs a target below the price")
        stop, target = tick(stop, down=False, size=inst["tick"]), tick(target, down=False, size=inst["tick"])
    elif side == "BUY":
        _require_power(False)
        book = _waiting(kite.orders(), symbol)
        if sum(_left(o) for o in book if o["transaction_type"] == "SELL" and o["order_type"] not in STOPS) > max(0, kite.intraday().get(symbol, 0)):
            raise GuardError("A short sale of this is still waiting. Cancel it first")
        _check_entry(value)
        if stop is None or not math.isfinite(stop) or not 0 < stop < min(price, ref):
            raise GuardError("Every real buy needs a stop loss below the price")
        if product == "MIS" and lower and stop <= lower:
            raise GuardError(f"The stop loss must be above {lower:,.2f}, the lowest price allowed today, or Zerodha refuses it")
        if target is None or not math.isfinite(target) or target <= price:
            raise GuardError("Every real buy needs a target above the price")
        stop, target = tick(stop, size=inst["tick"]), tick(target, size=inst["tick"])
    else:
        if product == "MIS":
            can = _closable(symbol, "SELL")[1]
        else:
            can = sum(h["sellable"] for h in kite.holdings() if h["tradingsymbol"] == symbol) + sum(
                max(0, p["qty"]) for p in kite.positions() if p["tradingsymbol"] == symbol and p["product"] == "CNC" and p["exchange"] == "NSE")
        if qty > can:
            raise GuardError(f"You can sell {max(0, can)} of these right now. To sell first and buy back today, choose Short sale")
        stop = target = None
    order = {"symbol": item["symbol"], "tradingsymbol": symbol, "isin": item.get("isin", ""), "side": side, "qty": qty, "type": order_type, "room": _room(quote, item),
             "price": limit, "product": product, "stop": stop, "target": target, "amo": not session, "tick": inst["tick"], "short": short, "cover": cover,
             "edge": upper if short else lower, "tag": EXIT_TAG if cover or side == "SELL" and not short and product == "MIS" else "skymoney" + secrets.token_hex(5), "plan": None if short or cover else plan}
    ticket = secrets.token_urlsafe(24)
    with _lock:
        for old in [k for k, t in _tickets.items() if t["auto"] == auto]:  # one live ticket at a time
            del _tickets[old]
        _tickets[ticket] = {"order": order, "until": time.monotonic() + TICKET_LIFE, "auto": auto}
    return {"ticket": ticket, "seconds": TICKET_LIFE, **order, "name": item["name"], "ref": ref, "value": round(value, 2),
            "fees": charges(item["kind"], side, product, value), "at_risk": round(abs(price - stop) * qty, 2) if stop else None,
            "exit_note": _exit_note(order)}


def prepare_exits(item: dict, stop: float | None, target: float | None, quote, plan: dict | None = None) -> dict:
    """Move the stop loss and target of shares you hold. Needs the same two steps as an order."""
    if not _power:
        raise GuardError("POWER mode is off")
    if quote is None:
        raise GuardError("No current price for this stock, so the change cannot be checked")
    if clock.is_session_time() and time.time() - quote.ts > 90:
        raise GuardError("Changing exits needs a live price while the market is open. Choose a live price source in Settings, or do it after 3:30 pm")
    symbol, price = kite.trading_symbol(item), quote.price
    inst = kite.instruments().get(symbol)
    qty = _held(kite.holdings(), kite.positions()).get(symbol, 0)
    if not inst or qty <= 0:
        raise GuardError("You do not hold this as delivery shares")
    if not stop or not target or not math.isfinite(stop) or not math.isfinite(target) or not 0 < stop < price < target:
        raise GuardError("The stop loss must be below the current price and the target above it")
    found = [g for g in kite.gtts() if g["symbol"] == symbol and g["status"] == "active"]
    if len(found) > 1 or (found and found[0]["type"] != "two-leg"):
        raise GuardError("This stock has other GTT orders in Kite. Change them there")
    stop, target = tick(stop, size=inst["tick"]), tick(target, size=inst["tick"])
    order = {"exits": True, "symbol": item["symbol"], "tradingsymbol": symbol, "qty": int(qty), "last": price, "stop": stop, "target": target, "tick": inst["tick"], "room": _room(quote, item),
             "gtt": found[0]["id"] if found else None, "plan": plan}
    ticket = secrets.token_urlsafe(24)
    with _lock:
        for k in [k for k, t in _tickets.items() if not t["auto"]]:
            del _tickets[k]
        _tickets[ticket] = {"order": order, "until": time.monotonic() + TICKET_LIFE, "auto": False}
    old = found[0]["triggers"] if found else [None, None]
    return {"ticket": ticket, "seconds": TICKET_LIFE, **order, "name": item["name"], "ref": price, "exit_note": f"If the stop is reached, the shares sell at the best price down to {order['room']:.0%} below it.", "old_stop": old[0], "old_target": old[1]}


def _held(holdings: list[dict], positions: list[dict]) -> dict[str, int]:
    """Delivery shares of each company that are still there to sell."""
    out: dict[str, int] = {}
    for h in holdings:
        out[h["tradingsymbol"]] = out.get(h["tradingsymbol"], 0) + h["left"]
    for p in positions:
        if p["product"] == "CNC" and p["qty"] > 0:
            out[p["tradingsymbol"]] = out.get(p["tradingsymbol"], 0) + p["qty"]
    return out


def _room(quote, item: dict) -> float:
    """A stop turns into a sale with a lowest price. Too close to the stop, and a fast fall
    jumps past it and nothing is sold. Too far, and in a share that may move only 5% a day
    it lies outside the day's limits, and Zerodha refuses the sale altogether."""
    band = (quote.upper - quote.lower) / (quote.upper + quote.lower) if quote.upper and quote.lower else 0.0
    narrow = band < 0.075 if band else item.get("series", "EQ") not in ("EQ", "", None)
    return NARROW_ROOM if narrow else ROOM


def _confirm_exits(o: dict) -> dict:
    if not _power:
        raise GuardError("POWER mode is off")
    db.log_live("exits", o)
    try:
        trigger = kite.place_exit_gtt(o["tradingsymbol"], o["qty"], o["last"], o["stop"], tick(o["stop"] * (1 - o["room"]), size=o["tick"]), o["target"], o["gtt"])
    except kite.KiteError as exc:
        db.log_live("exits_failed", {"symbol": o["symbol"], "message": str(exc)})
        raise GuardError(f"Zerodha did not change the exits: {exc}. Check them in Kite") from None
    remember(o["symbol"], o["plan"])
    return {"trigger_id": trigger, "symbol": o["symbol"]}


def remember(symbol: str, plan: dict | None) -> None:
    """Keep the holding period behind a real position, for the portfolio page."""
    if plan:
        before = db.one("SELECT body FROM live_plans WHERE symbol=?", (symbol,))
        advised = plan.get("advised") or (json.loads(before["body"]).get("advised") if before else None)
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO live_plans VALUES(?,?,?)", (symbol, json.dumps({**plan, "advised": advised}), time.time()))


def _exit_note(o: dict) -> str:
    if o["cover"]:
        return "This buys back what you sold short. Skymoney then cancels the stop-loss order that was guarding it, so keep the app open until it has filled."
    room = f"{o['room']:.0%}"
    if o["short"]:
        return f"Once filled, Skymoney places a stop-loss order that buys back if the price rises to your stop, paying up to {room} above it if it must. You buy back at the target yourself, before 3:15 pm. Keep the app open while the position is. A short sale left open is closed by Zerodha near the end of the day, for an extra fee."
    if o["side"] == "SELL":
        return ""
    if o["product"] == "MIS":
        return f"Once filled, Skymoney places a stop-loss order that sells down to {room} below your stop. You book the target yourself, and Zerodha closes intraday trades near the end of the day."
    return f"Once filled, Skymoney places a GTT that sells at the stop loss or the target, whichever comes first. In a fast fall it accepts down to {room} below the stop. Keep the app open until then."


def ticket(name: str) -> dict | None:
    """What an order preview is about, without using it up."""
    with _lock:
        found = _tickets.get(name)
    return dict(found["order"]) if found else None


def confirm(ticket: str) -> dict:
    with _lock:
        found = _tickets.pop(ticket, None)  # single use, even if what follows fails
    if not found or time.monotonic() > found["until"]:
        raise GuardError("This order preview has expired. Review it again")
    o = found["order"]
    if o.get("exits"):
        return _confirm_exits(o)
    closing = o["side"] == "SELL" and not o["short"] or o["cover"]
    _require_power(closing)
    if closing and o["product"] == "MIS" and o["qty"] > _closable(o["tradingsymbol"], o["side"])[1]:
        raise GuardError("This position changed since the preview: its stop loss may have closed it. Look at your portfolio, then review again")
    db.log_live("order", o)
    if not closing:  # written down before it is sent: a crash right now must not leave it without a stop loss
        _await(o["tag"], o, "sending")
    try:
        order_id = kite.place_order(o["tradingsymbol"], o["side"], o["qty"], o["type"], o["product"], o["price"], amo=o["amo"], tag=o["tag"])
    except Exception as exc:
        unknown = exc.unknown if isinstance(exc, kite.KiteError) else True  # an answer we cannot read says nothing
        db.log_live("order_failed", {"symbol": o["symbol"], "message": str(exc) if isinstance(exc, kite.KiteError) else type(exc).__name__, "unknown": unknown})
        if unknown:
            if not closing:  # it may still fill, so look for it by its tag and guard it
                _await(o["tag"], o, "searching")
            raise Unsure("No clear answer from Zerodha. The order MAY have gone through: check your order book before trying again") from None
        if not closing:
            with db.tx() as c:
                c.execute("DELETE FROM protect WHERE order_id=?", (o["tag"],))
        if exc.status == 428:
            raise GuardError("CDSL needs your approval before these shares can be sold", kite.authorise_url(o["isin"], o["qty"])) from None
        raise GuardError(f"Zerodha refused the order: {exc}") from None
    if not closing:
        with db.tx() as c:
            c.execute("DELETE FROM protect WHERE order_id=?", (o["tag"],))
            _await(order_id, o, "waiting")
    if o["side"] == "BUY" and not o["cover"]:
        remember(o["symbol"], o["plan"])
    return {"order_id": order_id, "amo": o["amo"]}


def _await(key: str, o: dict, status: str) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO protect VALUES(?,?,?,?)", (key, json.dumps(o), status, time.time()))


def protect_filled() -> list[str]:
    """Place the stop and target for real buys once they fill. Runs in the
    background, also while halted: protection must never be switched off."""
    global _first_pass
    with _protecting:
        notes = []
        if _first_pass:  # the app died while placing one of these
            _first_pass = False
            for row in db.rows("SELECT * FROM protect WHERE status='placing'"):
                _mark(row["order_id"], "unclear")
                notes.append(f"{json.loads(row['body'])['symbol']}: check in Kite whether its stop loss exists. Skymoney closed while placing it")
            midnight = clock.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            for row in db.rows("SELECT * FROM protect WHERE status='sending'"):  # or while sending the order itself
                if row["at"] >= midnight:
                    _await(row["order_id"], json.loads(row["body"]), "searching")
                else:  # Zerodha's order book only goes back to this morning
                    _mark(row["order_id"], "unclear")
                    notes.append(f"{json.loads(row['body'])['symbol']}: Skymoney closed while sending this order on an earlier day. Check in Kite whether it went through and has a stop loss")
        if db.one("SELECT 1 FROM protect WHERE status='searching'") and kite.connected():
            _search(notes)
        waiting = db.rows("SELECT * FROM protect WHERE status='waiting'")
        if waiting and kite.connected():
            _protect(waiting, notes)
        _tidy(notes)
        return notes


def _search(notes: list[str]) -> None:
    """Zerodha gave no clear answer to these orders. Find out whether they exist."""
    tags = {o["tag"]: str(o["order_id"]) for o in kite.orders() if o.get("tag")}
    for row in db.rows("SELECT * FROM protect WHERE status='searching'"):
        o = json.loads(row["body"])
        if order_id := tags.get(o["tag"]):
            with db.tx() as c:
                c.execute("UPDATE protect SET order_id=?, status='waiting' WHERE order_id=?", (order_id, row["order_id"]))
            if o["side"] == "BUY":
                remember(o["symbol"], o["plan"])
            notes.append(f"{o['symbol']}: the unclear order did reach Zerodha. Skymoney is watching it")
        elif time.time() - row["at"] > 300:
            _mark(row["order_id"], "lost")
            notes.append(f"{o['symbol']}: the unclear order is not in Zerodha's order book, so nothing was bought or sold. Check in Kite")


def _missed(key: str) -> bool:
    """True on the second pass in a row that something is wrong, and only then."""
    _misses[key] = _misses.get(key, 0) + 1
    return _misses[key] == 2


def _fit(orders: list[dict], extra: int, name: str, notes: list[str]) -> bool:
    """Cancel or shrink our own waiting orders until `extra` fewer shares are left in them."""
    acted = False
    for o in orders:
        if extra <= 0:
            break
        cut = min(extra, _left(o))
        try:
            if cut == _left(o):
                kite.cancel_order(o["variety"], str(o["order_id"]))
            else:
                kite.resize_order(o, int(o["quantity"]) - cut)
            _misses.pop(str(o["order_id"]), None)
            acted = True
        except kite.KiteError:  # often it just filled, and the next pass sees that
            if _missed(str(o["order_id"])):
                notes.append(f"{name}: could not change a leftover order that may open a new position. Check in Kite now")
        extra -= cut
    return acted


def _tidy(notes: list[str]) -> None:
    """Keep the orders that close an intraday position in step with the position itself.
    One left over after the position is gone would open a new one, with no stop loss."""
    start = clock.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    rows = [(r, o) for r in db.rows("SELECT * FROM protect WHERE status IN ('waiting','protected','failed','unclear') AND at>=?", (start,))
            if (o := json.loads(r["body"]))["product"] == "MIS" and (r["status"] != "waiting" or o.get("guarded"))]
    if not rows or not kite.connected():
        return
    book, held = kite.orders(), kite.intraday()  # in this order, so the position is never older than the orders
    known = {str(o["order_id"]) for o in book}
    for symbol in {o["tradingsymbol"] for _, o in rows}:
        if symbol not in held:
            continue
        qty, here, name = held[symbol], [(r, o) for r, o in rows if o["tradingsymbol"] == symbol], next(o["symbol"] for _, o in rows if o["tradingsymbol"] == symbol)
        live = _waiting(book, symbol)
        closes = "BUY" if qty < 0 else "SELL"
        ours = [o for o in live if o.get("tag") in (STOP_TAG, EXIT_TAG)]
        wrong = [o for o in ours if not qty or o["transaction_type"] != closes]
        if _fit(wrong, sum(map(_left, wrong)), name, notes) and not qty:
            notes.append(f"{name}: position closed, so its leftover orders were cancelled")
        if not qty:
            # An order we placed can take a moment to show up, so wait until it was seen.
            if not ours and all(o["stop_id"] in known if o.get("stop_id") else time.time() - r["at"] > 120 for r, o in here):
                for r, _ in here:
                    if r["status"] != "waiting":  # the rest of that order may still fill
                        _mark(r["order_id"], "closed")
            continue
        stops = [o for o in live if o["transaction_type"] == closes and o["order_type"] in STOPS]  # also those placed by hand in Kite
        exits = [o for o in ours if o["transaction_type"] == closes and o["order_type"] not in STOPS]
        covered = sum(map(_left, stops))
        _fit([o for o in stops if o.get("tag") == STOP_TAG], covered - abs(qty), name, notes)
        _fit(exits, sum(map(_left, exits)) - abs(qty), name, notes)
        closing_time = clock.now().time() >= clock.INTRADAY_EXIT  # Zerodha cancels stops just before it closes day trades
        if covered < abs(qty) and not closing_time and any(r["status"] == "protected" for r, _ in here):
            if _missed("bare " + symbol):
                notes.append(f"{name}: NO STOP LOSS on {abs(qty) - covered} of your {abs(qty)} shares. Zerodha refused or cancelled it. Place it in Kite now, or close the position")
        else:
            _misses.pop("bare " + symbol, None)


def _protect(waiting: list[dict], notes: list[str]) -> None:
    book = {str(o["order_id"]): o for o in kite.orders()}
    held = None
    for row in waiting:
        o, live = json.loads(row["body"]), book.get(row["order_id"])
        if live is None:
            if time.time() - row["at"] > 86400:
                _mark(row["order_id"], "lost")
                notes.append(f"{o['symbol']}: could not find the order, so no stop loss was placed. Check in Kite")
            continue
        filled, final = int(live["filled_quantity"] or 0), live["status"] in FINAL
        short, day, guarded = o.get("short", False), o["product"] == "MIS", o.get("guarded", 0)
        if not filled or not final and not day:  # a day trade is guarded from its first share, others once the order is done
            if final:
                _mark(row["order_id"], "not filled")
            continue
        new = filled - guarded
        if day:
            held = kite.intraday() if held is None else held
            if o["tradingsymbol"] in held:  # part or all of it may already be closed again
                stops = sum(_left(x) for x in _waiting(list(book.values()), o["tradingsymbol"]) if x["order_type"] in STOPS and x["transaction_type"] == ("BUY" if short else "SELL"))
                new = min(new, max(0, held[o["tradingsymbol"]] * (-1 if short else 1) - stops))
            o["guarded"] = filled
            if not new:
                if final:
                    _await(row["order_id"], o, "protected" if o.get("stop_id") else "closed")
                    if not o.get("stop_id"):
                        notes.append(f"{o['symbol']}: this position is already closed, so it needs no stop loss")
                continue
        # Mark first: if the app dies midway we would rather miss than sell twice.
        _mark(row["order_id"], "placing")
        try:
            room = o.get("room", NARROW_ROOM)
            limit = tick(o["stop"] * (1 + room if short else 1 - room), down=not short, size=o["tick"])
            if day:
                if edge := o.get("edge"):  # Zerodha refuses prices outside the day's circuit limits
                    limit = min(limit, edge) if short else max(limit, edge)
                before = book.get(o.get("stop_id", ""))
                if before and before["status"] == "TRIGGER PENDING":  # more shares filled, so the same stop grows
                    kite.resize_order(before, int(before["quantity"]) + new)
                else:
                    o["stop_id"] = kite.place_order(o["tradingsymbol"], "BUY" if short else "SELL", new, "SL", "MIS", limit, o["stop"], tag=STOP_TAG)
            else:
                kite.place_exit_gtt(o["tradingsymbol"], filled, float(live["average_price"] or 0), o["stop"], limit, o["target"])
            _await(row["order_id"], o, "protected" if final else "waiting")
            notes.append(f"{o['symbol']}: {'sold short' if short else 'bought'} {filled}{'' if final else ' so far'}, stop loss {'' if day else 'and target '}placed")
            db.log_live("protected", {"symbol": o["symbol"], "qty": filled})
        except kite.KiteError as exc:
            _await(row["order_id"], o, "failed")
            db.log_live("protect_failed", {"symbol": o["symbol"], "message": str(exc)})
            notes.append(f"{o['symbol']}: {'sold short' if short else 'bought'}, but the STOP LOSS FAILED ({exc}). Place it in Kite now")


def watch_exits() -> list[str]:
    """Did every stop or target that was reached really sell? A GTT that has fired is used
    up, so shares it failed to sell have no stop loss any more. Looks once after the app
    starts, then once a minute while the market is open or an alarm is on. Only looks:
    selling is up to the user. Returns the alarms that are new."""
    global _looked
    session = clock.is_session_time()
    if time.time() - _looked < 60 or _looked and not (session or alarms or _doubts):
        return []
    _looked = time.time()
    found = kite.gtts()  # before the order book, so that every sale they led to is in it
    book = {str(o["order_id"]): o for o in kite.orders()}
    guarded = {g["symbol"] for g in found if g["status"] == "active" and g["side"] == "SELL"}
    spent = [g for g in found if g["side"] == "SELL" and g["symbol"] not in guarded and g["status"] in ("triggered", "disabled", "rejected", "expired")]
    held = _held(kite.holdings(), kite.positions()) if spent else {}
    bad, waiting = {}, {}
    for g in spent:
        key, name, qty = f"gtt {g['id']}", kite.plain_symbol(g["symbol"]), min(held.get(g["symbol"], 0), int(g["qty"] or 0))
        fired = g["fired"] or {}
        o, left = book.get(fired.get("order_id")), f"You still hold {qty} with NO STOP LOSS. Sell in Kite now, or set new exits"
        if qty <= 0 or o and o["status"] == "COMPLETE":
            continue
        if g["status"] != "triggered":
            bad[key] = f"{name}: Zerodha switched off its automatic exit ({g['status']}). {left}"
        elif not fired:
            waiting[key] = f"{name}: its stop loss or target was reached, but no sale has followed. {left}"
        elif not fired["order_id"]:
            bad[key] = f"{name}: the {fired['what']} was reached, but Zerodha REFUSED the sale. {fired['why'].rstrip('.') + '. ' if fired['why'] else ''}{left}"
        elif o and o["status"] not in FINAL:
            waiting[key] = f"{name}: the {fired['what']} was reached, but {_left(o)} shares are NOT SOLD. The order waits for {rupees(fired['price'], 2)} or more. Open Kite and sell at today's price"
        else:
            bad[key] = f"{name}: the {fired['what']} was reached, but the sale did not go through. {left}"
    for k, o in book.items():  # the stop of a day trade waits as an ordinary limit order once it has fired
        if o["order_type"] in STOPS and o["product"] == "MIS" and o["status"] == "OPEN" and _left(o) > 0:
            waiting[f"stop {k}"] = f"{kite.plain_symbol(o['tradingsymbol'])}: the stop loss was reached, but {_left(o)} shares are NOT {'SOLD' if o['transaction_type'] == 'SELL' else 'BOUGHT BACK'}. Open Kite and close the position now"
    # A sale may need a moment, so while the market is open it must still be waiting a minute later.
    bad |= {k: text for k, text in waiting.items() if k in _doubts or not session}
    _doubts.clear()
    _doubts.update(waiting)
    new = [text for k, text in bad.items() if k not in alarms and k not in _quiet]
    alarms.clear()
    alarms.update({k: text for k, text in bad.items() if k not in _quiet})
    for text in new:
        db.log_live("exit_not_filled", {"message": text})
    return new


def dismiss(key: str) -> None:
    """The user has read this alarm."""
    if key in alarms:
        _quiet.add(key)
        del alarms[key]


def cancel(order_id: str) -> None:
    """Cancel a waiting order, unless it is the stop loss of an open day trade."""
    o = next((o for o in kite.orders() if str(o["order_id"]) == order_id), None)
    if o is None:
        raise GuardError("That order is not in today's order book")
    if o["order_type"] in STOPS and o["product"] == "MIS":
        qty = kite.intraday().get(o["tradingsymbol"], 0)
        if qty and o["transaction_type"] == ("BUY" if qty < 0 else "SELL"):
            raise GuardError("This stop loss guards an open position. Close the position instead, and Skymoney then cancels it")
    kite.cancel_order(o["variety"], order_id)
    db.log_live("cancel", {"order_id": order_id})


def _mark(order_id: str, status: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE protect SET status=? WHERE order_id=?", (status, order_id))

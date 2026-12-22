"""The gate in front of real money.

Every POWER order needs two steps: `prepare` checks it and returns a ticket that
describes exactly what will happen, and `confirm` spends that ticket once, within
a minute. No other code path reaches Zerodha's order endpoints, and nothing the
AI or a scan produces can confirm a ticket.
"""

from __future__ import annotations

import json
import math
import secrets
import threading
import time

from .. import clock, config, db
from ..analysis.plan import tick
from . import kite
from .costs import charges

TICKET_LIFE = 60
_lock = threading.Lock()
_tickets: dict[str, dict] = {}
_power = False
_halted = False
_protecting = threading.Lock()
_first_pass = True


class GuardError(Exception):
    def __init__(self, message: str, url: str = ""):
        super().__init__(message)
        self.url = url


def power_on() -> bool:
    return _power


def halted() -> bool:
    return _halted


def set_power(on: bool, phrase: str = "") -> None:
    """The app always starts in TEST. Turning POWER on takes a typed word."""
    global _power, _halted
    if on:
        if phrase != "POWER":
            raise GuardError("Type POWER to switch on real trading")
        if not kite.connected():
            raise GuardError("Connect Zerodha in Settings first")
        kite.funds()  # proves the session works before we claim it does
        _halted = False
    with _lock:
        _power = on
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
    for o in kite.orders():
        if o["status"] in ("OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED", "OPEN PENDING", "VALIDATION PENDING", "PUT ORDER REQ RECEIVED"):
            # A stop order protecting an open intraday position must survive.
            if o["transaction_type"] == "SELL" and o["order_type"] in ("SL", "SL-M"):
                continue
            try:
                kite.cancel_order(o["variety"], str(o["order_id"]))
                cancelled += 1
            except kite.KiteError:
                failed += 1
    db.log_live("halt", {"cancelled": cancelled, "failed": failed})
    return {"cancelled": cancelled, "failed": failed}


def _require_power(side: str) -> None:
    if not _power:
        raise GuardError("POWER mode is off")
    if _halted and side != "SELL":  # a halt must never trap you in a position
        raise GuardError("Trading is halted. Switch POWER off and on again to resume")


def _today_orders() -> int:
    start = clock.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return db.one("SELECT COUNT(*) AS n FROM live_log WHERE event='order' AND at>=?", (start,))["n"]


def prepare(item: dict, side: str, qty: int, order_type: str, limit: float | None, product: str, stop: float | None, target: float | None,
            quote) -> dict:
    _require_power(side)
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
    if side == "BUY":
        # Limits apply to buys only: nothing should ever block you from getting out.
        if value > config.get("power_max_order"):
            raise GuardError(f"Order value ₹{value:,.0f} is above your limit of ₹{config.get('power_max_order'):,.0f} (Settings)")
        if _today_orders() >= config.get("power_max_daily_orders"):
            raise GuardError("You have reached your daily order limit (Settings)")
        if kite.day_pnl() <= -config.get("power_max_daily_loss"):
            raise GuardError("You have reached your daily loss limit. No more buying today")
        cash = kite.funds()["available"]
        if value * 1.003 > cash:
            raise GuardError(f"Not enough funds: ₹{cash:,.0f} available")
        if stop is None or not math.isfinite(stop) or not 0 < stop < price:
            raise GuardError("Every real buy needs a stop loss below the price")
        if target is None or not math.isfinite(target) or target <= price:
            raise GuardError("Every real buy needs a target above the price")
        stop, target = tick(stop, size=inst["tick"]), tick(target, size=inst["tick"])
    else:
        held = {h["tradingsymbol"]: h["sellable"] for h in kite.holdings()}
        for p in kite.positions():
            if p["product"] == product and p["exchange"] == "NSE":
                held[p["tradingsymbol"]] = (held.get(p["tradingsymbol"], 0) if product == "CNC" else 0) + max(0, p["qty"])
        if qty > held.get(symbol, 0):
            raise GuardError(f"You can sell {max(0, held.get(symbol, 0))} of these right now. Short selling is blocked")
        stop = target = None
    order = {"symbol": item["symbol"], "tradingsymbol": symbol, "isin": item.get("isin", ""), "side": side, "qty": qty, "type": order_type,
             "price": limit, "product": product, "stop": stop, "target": target, "amo": not session, "tick": inst["tick"]}
    ticket = secrets.token_urlsafe(24)
    with _lock:
        _tickets.clear()  # one live ticket at a time
        _tickets[ticket] = {"order": order, "until": time.monotonic() + TICKET_LIFE}
    return {"ticket": ticket, "seconds": TICKET_LIFE, **order, "name": item["name"], "ref": ref, "value": round(value, 2),
            "fees": charges(item["kind"], side, product, value), "at_risk": round((price - stop) * qty, 2) if stop else None,
            "exit_note": _exit_note(order)}


def _exit_note(o: dict) -> str:
    if o["side"] == "SELL":
        return ""
    if o["product"] == "MIS":
        return "Once filled, Skymoney places a stop-loss order. You book the target yourself, and Zerodha closes intraday trades near the end of the day."
    return "Once filled, Skymoney places a GTT that sells at the stop loss or the target, whichever comes first. Keep the app open until then."


def confirm(ticket: str) -> dict:
    with _lock:
        found = _tickets.pop(ticket, None)  # single use, even if what follows fails
    if not found or time.monotonic() > found["until"]:
        raise GuardError("This order preview has expired. Review it again")
    o = found["order"]
    _require_power(o["side"])
    db.log_live("order", o)
    try:
        order_id = kite.place_order(o["tradingsymbol"], o["side"], o["qty"], o["type"], o["product"], o["price"], amo=o["amo"], tag="skymoney")
    except kite.KiteError as exc:
        db.log_live("order_failed", {"symbol": o["symbol"], "message": str(exc), "unknown": exc.unknown})
        if exc.status == 428:
            raise GuardError("CDSL needs your approval before these shares can be sold", kite.authorise_url(o["isin"], o["qty"])) from None
        if exc.unknown:
            raise GuardError("No clear answer from Zerodha. The order MAY have gone through: check your order book before trying again") from None
        raise GuardError(f"Zerodha refused the order: {exc}") from None
    if o["side"] == "BUY":
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO protect VALUES(?,?,'waiting',?)", (order_id, json.dumps(o), time.time()))
    return {"order_id": order_id, "amo": o["amo"]}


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
        waiting = db.rows("SELECT * FROM protect WHERE status='waiting'")
        if waiting and kite.connected():
            _protect(waiting, notes)
        return notes


def _protect(waiting: list[dict], notes: list[str]) -> None:
    book = {str(o["order_id"]): o for o in kite.orders()}
    for row in waiting:
        o, live = json.loads(row["body"]), book.get(row["order_id"])
        if live is None:
            if time.time() - row["at"] > 86400:
                _mark(row["order_id"], "lost")
                notes.append(f"{o['symbol']}: could not find the order, so no stop loss was placed. Check Kite")
            continue
        filled = int(live["filled_quantity"] or 0)
        if live["status"] not in ("COMPLETE", "CANCELLED", "REJECTED"):
            continue
        if not filled:
            _mark(row["order_id"], "not filled")
            continue
        # Mark first: if the app dies midway we would rather miss than sell twice.
        _mark(row["order_id"], "placing")
        try:
            average = float(live["average_price"] or 0)
            limit = tick(o["stop"] * 0.99, size=o["tick"])  # room to fill in a fast fall
            if o["product"] == "MIS":
                kite.place_order(o["tradingsymbol"], "SELL", filled, "SL", "MIS", limit, o["stop"], tag="skymoneysl")
            else:
                kite.place_exit_gtt(o["tradingsymbol"], filled, average, o["stop"], limit, o["target"])
            _mark(row["order_id"], "protected")
            notes.append(f"{o['symbol']}: bought {filled}, stop loss {'' if o['product'] == 'MIS' else 'and target '}placed")
            db.log_live("protected", {"symbol": o["symbol"], "qty": filled})
        except kite.KiteError as exc:
            _mark(row["order_id"], "failed")
            db.log_live("protect_failed", {"symbol": o["symbol"], "message": str(exc)})
            notes.append(f"{o['symbol']}: bought, but the STOP LOSS FAILED ({exc}). Place it in Kite now")


def _mark(order_id: str, status: str) -> None:
    with db.tx() as c:
        c.execute("UPDATE protect SET status=? WHERE order_id=?", (status, order_id))

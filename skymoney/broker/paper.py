"""The TEST account: virtual money, real prices, real costs.

Orders never fill on a price older than the order. After hours they wait for the
next session, exactly as they would at a broker.
"""

from __future__ import annotations

import math
import time

from .. import clock, config, db
from ..data import feeds, prices
from .costs import charges

INTRADAY_LEVERAGE = 1.0  # no borrowed money in TEST


class OrderError(ValueError):
    pass


def account() -> dict:
    row = db.one("SELECT * FROM account WHERE id=1")
    if row is None:
        reset()
        row = db.one("SELECT * FROM account WHERE id=1")
    return row


def reset() -> None:
    start = config.get("test_capital")
    with db.tx() as c:
        for table in ("positions", "orders", "equity"):
            c.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608 - fixed names above, no input
        c.execute("INSERT OR REPLACE INTO account VALUES(1,?,?,?)", (start, start, time.time()))


def available() -> float:
    held = db.one("SELECT COALESCE(SUM(blocked),0) AS b FROM orders WHERE status='PENDING'")["b"]
    return account()["cash"] - held


def positions() -> list[dict]:
    return db.rows("SELECT * FROM positions ORDER BY opened")


def place(item: dict, side: str, qty: float, kind: str, limit: float | None, product: str, stop: float | None, target: float | None) -> dict:
    """Queue an order. `item` comes from our own universe, not from the screen."""
    symbol, asset = item["symbol"], item["kind"]
    if side not in ("BUY", "SELL") or kind not in ("MARKET", "LIMIT") or product not in ("CNC", "MIS"):
        raise OrderError("Unsupported order type")
    if not math.isfinite(qty) or qty <= 0 or qty > 1e8 or (asset != "mf" and qty != int(qty)):
        raise OrderError("Quantity must be a whole number above zero")
    if product == "MIS" and (asset in ("mf", "bond") or item.get("series", "EQ") != "EQ"):
        raise OrderError("Intraday trading is not available for this security")
    if product == "MIS" and clock.is_session_time() and clock.now().time() >= clock.INTRADAY_EXIT:
        raise OrderError("Too late for an intraday trade: positions close at 3:15 pm")
    ref = item["close"] if asset in ("mf", "bond") else None
    if ref is None:
        q = feeds.quotes([item]).get(symbol)
        ref = q.price if q else item["close"]
    if kind == "LIMIT":
        if not limit or not math.isfinite(limit) or not 0.5 * ref <= limit <= 1.5 * ref:
            raise OrderError("Limit price must be within 50% of the current price")
    price = limit if kind == "LIMIT" else ref
    for level, name in ((stop, "Stop loss"), (target, "Target")):
        if level is not None and (not math.isfinite(level) or level <= 0):
            raise OrderError(f"{name} is not a valid price")
    if side == "BUY":
        if stop is not None and stop >= price:
            raise OrderError("Stop loss must be below the buy price")
        if target is not None and target <= price:
            raise OrderError("Target must be above the buy price")
    with db.tx() as c:
        held = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,))
        if side == "SELL":
            waiting = db.one("SELECT COALESCE(SUM(qty),0) AS q FROM orders WHERE symbol=? AND side='SELL' AND status='PENDING'", (symbol,))["q"]
            if not held or qty > held["qty"] - waiting + 1e-9:
                raise OrderError("You do not hold that many. TEST mode does not allow short selling")
            product, blocked = held["product"], 0.0
        else:
            if held and held["product"] != product:
                raise OrderError("You already hold this with a different product type")
            if not held and len(positions()) >= config.get("max_open_positions"):
                raise OrderError("You are at your maximum number of open positions")
            value = qty * price * (1 + (config.get("slippage_bps") / 1e4 if kind == "MARKET" else 0))
            blocked = value * (1.02 if kind == "MARKET" and asset != "mf" else 1) + charges(asset, "BUY", product, value)
            if blocked > available():
                raise OrderError("Not enough TEST cash for this order")
        cur = c.execute("INSERT INTO orders(symbol,name,kind,side,qty,type,price,product,stop,target,status,note,placed,blocked) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,'PENDING',?,?,?)",
                        (symbol, item["name"], asset, side, qty, kind, limit, product, stop, target, "Waiting for a fresh price", time.time(), blocked))
        order_id = cur.lastrowid
    return {"id": order_id, "status": "PENDING"}


def cancel(order_id: int) -> None:
    with db.tx() as c:
        done = c.execute("UPDATE orders SET status='CANCELLED', note='Cancelled by you', blocked=0, done=? WHERE id=? AND status='PENDING'",
                         (time.time(), order_id))
        if done.rowcount != 1:
            raise OrderError("That order is no longer pending")


def set_exits(symbol: str, stop: float | None, target: float | None) -> None:
    for level in (stop, target):
        if level is not None and (not math.isfinite(level) or level <= 0):
            raise OrderError("Not a valid price")
    if stop and target and stop >= target:
        raise OrderError("Stop loss must be below the target")
    with db.tx() as c:
        if c.execute("UPDATE positions SET stop=?, target=? WHERE symbol=?", (stop, target, symbol)).rowcount != 1:
            raise OrderError("You do not hold that")


def _fill(order: dict, price: float, at: float) -> None:
    """Move cash and shares for one order, all or nothing."""
    qty, side, asset, product, symbol = order["qty"], order["side"], order["kind"], order["product"], order["symbol"]
    value = qty * price
    fee = charges(asset, side, product, value)
    with db.tx() as c:
        if db.one("SELECT status FROM orders WHERE id=?", (order["id"],))["status"] != "PENDING":
            return
        held, pnl = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,)), None
        if side == "BUY":
            if value + fee > account()["cash"] + 0.01:
                c.execute("UPDATE orders SET status='REJECTED', note='Price moved: not enough cash', blocked=0, done=? WHERE id=?", (at, order["id"]))
                return
            c.execute("UPDATE account SET cash=cash-? WHERE id=1", (value + fee,))
            if held:
                total = held["qty"] + qty
                c.execute("UPDATE positions SET qty=?, avg=?, stop=COALESCE(?,stop), target=COALESCE(?,target), fees=fees+? WHERE symbol=?",
                          (total, (held["qty"] * held["avg"] + value) / total, order["stop"], order["target"], fee, symbol))
            else:
                c.execute("INSERT INTO positions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (symbol, order["name"], asset, product, qty, price, order["stop"], order["target"], at, at, fee))
        else:
            if not held or qty > held["qty"] + 1e-9:
                c.execute("UPDATE orders SET status='REJECTED', note='Position already closed', done=? WHERE id=?", (at, order["id"]))
                return
            share = held["fees"] * qty / held["qty"]
            pnl = value - fee - share - qty * held["avg"]
            c.execute("UPDATE account SET cash=cash+? WHERE id=1", (value - fee,))
            if held["qty"] - qty < 1e-6:
                c.execute("DELETE FROM positions WHERE symbol=?", (symbol,))
            else:
                c.execute("UPDATE positions SET qty=qty-?, fees=fees-? WHERE symbol=?", (qty, share, symbol))
        c.execute("UPDATE orders SET status='FILLED', fill=?, fees=?, pnl=?, done=?, blocked=0, note=? WHERE id=?",
                  (price, fee, pnl, at, order["note"] if order["note"] != "Waiting for a fresh price" else "Filled", order["id"]))


def _exit(pos: dict, price: float, why: str, at: float) -> None:
    with db.tx() as c:
        c.execute("UPDATE orders SET status='CANCELLED', note='Replaced by automatic exit', done=? WHERE symbol=? AND side='SELL' AND status='PENDING'",
                  (at, pos["symbol"]))
        cur = c.execute("INSERT INTO orders(symbol,name,kind,side,qty,type,product,status,note,placed) VALUES(?,?,?,'SELL',?,'MARKET',?,'PENDING',?,?)",
                        (pos["symbol"], pos["name"], pos["kind"], pos["qty"], pos["product"], why, at))
        _fill(db.one("SELECT * FROM orders WHERE id=?", (cur.lastrowid,)), price, at)


def step(lookup) -> int:
    """Match waiting orders and exits against fresh prices. Returns events."""
    pending, held = db.rows("SELECT * FROM orders WHERE status='PENDING'"), positions()
    names = {r["symbol"] for r in pending} | {r["symbol"] for r in held}
    if not names:
        return 0
    items = [i for s in names if (i := lookup(s))]
    live = feeds.quotes([i for i in items if i["kind"] not in ("mf", "bond")])
    slow = {i["symbol"]: i for i in items if i["kind"] in ("mf", "bond")}
    slip, events = config.get("slippage_bps") / 1e4, 0
    settle = clock.last_close_time().timestamp()
    for o in pending:
        if o["symbol"] in slow:  # once a day, at that day's official price
            if settle > o["placed"]:
                price = slow[o["symbol"]]["close"]
                if o["type"] == "MARKET" or (price <= o["price"] if o["side"] == "BUY" else price >= o["price"]):
                    _fill(o, price, settle)
                    events += 1
            continue
        q = live.get(o["symbol"])
        if not q or q.ts <= o["placed"]:
            continue
        up = o["side"] == "BUY"
        if o["type"] == "LIMIT":
            if (up and q.price <= o["price"]) or (not up and q.price >= o["price"]):
                _fill(o, q.price, q.ts)
                events += 1
        else:
            book = (q.asks if up else q.bids) if feeds.active().realtime else []
            price = max(q.price, book[0][0]) if up and book else min(q.price, book[0][0]) if book else q.price
            _fill(o, price * (1 + slip if up else 1 - slip), q.ts)
            events += 1
    for pos in positions():
        q = live.get(pos["symbol"])
        if not q or q.ts <= pos["checked"]:
            continue
        if pos["stop"] and q.price <= pos["stop"]:
            _exit(pos, q.price * (1 - slip), "Stop loss hit", q.ts)
            events += 1
        elif pos["target"] and q.price >= pos["target"]:
            _exit(pos, q.price * (1 - slip), "Target hit", q.ts)
            events += 1
        elif pos["product"] == "MIS" and _past_intraday_exit(pos, q.ts):
            _exit(pos, q.price * (1 - slip), "Intraday auto square-off", q.ts)
            events += 1
        else:
            with db.tx() as c:
                c.execute("UPDATE positions SET checked=? WHERE symbol=?", (q.ts, pos["symbol"]))
    return events


def _past_intraday_exit(pos: dict, ts: float) -> bool:
    from datetime import datetime
    opened, seen = datetime.fromtimestamp(pos["opened"], clock.IST), datetime.fromtimestamp(ts, clock.IST)
    return seen.date() > opened.date() or seen.time() >= clock.INTRADAY_EXIT


def catch_up() -> int:
    """After the app was closed: replay the missed days so stops still count."""
    from datetime import datetime
    held = [p for p in positions() if p["kind"] in ("equity", "etf") and (p["stop"] or p["target"])]
    frames = prices.load([p["symbol"] for p in held]) if held else {}
    slip, events = config.get("slippage_bps") / 1e4, 0
    for pos in held:
        f = frames.get(pos["symbol"])
        if f is None:
            continue
        seen = datetime.fromtimestamp(pos["checked"], clock.IST)
        # The day last checked is skipped: we cannot tell which part of its range came after.
        for day, bar in f[f.index.date > seen.date()].iterrows():
            at = datetime(day.year, day.month, day.day, 15, 30, tzinfo=clock.IST).timestamp()
            if pos["stop"] and bar["low"] <= pos["stop"]:
                _exit(pos, min(pos["stop"], bar["open"]) * (1 - slip), "Stop loss hit while the app was closed", at)
            elif pos["target"] and bar["high"] >= pos["target"]:
                _exit(pos, max(pos["target"], bar["open"]) * (1 - slip), "Target hit while the app was closed", at)
            else:
                continue
            events += 1
            break
        else:
            if len(f) and f.index[-1].date() > seen.date():
                last = f.index[-1]
                at = datetime(last.year, last.month, last.day, 15, 30, tzinfo=clock.IST).timestamp()
                with db.tx() as c:
                    c.execute("UPDATE positions SET checked=? WHERE symbol=?", (at, pos["symbol"]))
    return events


def summary(lookup) -> dict:
    acct, held = account(), positions()
    items = {p["symbol"]: lookup(p["symbol"]) for p in held}
    live = feeds.quotes([i for i in items.values() if i and i["kind"] not in ("mf", "bond")])
    out, value = [], 0.0
    for p in held:
        q, item = live.get(p["symbol"]), items[p["symbol"]]
        price = q.price if q else item["close"] if item else p["avg"]
        worth = price * p["qty"]
        value += worth
        out.append({**p, "price": price, "value": worth, "pnl": worth - p["qty"] * p["avg"] - p["fees"],
                    "pnl_pct": 100 * (price / p["avg"] - 1), "day_pct": 100 * (price / q.prev_close - 1) if q and q.prev_close else None})
    total = acct["cash"] + value
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO equity VALUES(?,?)", (clock.now().date().isoformat(), total))
    closed = db.rows("SELECT pnl FROM orders WHERE status='FILLED' AND side='SELL' AND pnl IS NOT NULL")
    wins = [r["pnl"] for r in closed if r["pnl"] > 0]
    return {"cash": acct["cash"], "available": available(), "start": acct["start"], "holdings": value, "total": total, "pnl": total - acct["start"],
            "positions": out, "closed": len(closed), "wins": len(wins), "realised": sum(r["pnl"] for r in closed),
            "curve": db.rows("SELECT day, value FROM equity ORDER BY day")}

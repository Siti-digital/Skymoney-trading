"""The TEST account: virtual money, real prices, real costs.

Orders never fill on a price older than the order. After hours they wait for the
next session, exactly as they would at a broker. At a daily price limit nobody is on
the other side, so an order waits there until the share trades freely. A short sale is a position with
a negative quantity: sold first, bought back the same day.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime

import numpy as np
import pandas as pd

from .. import clock, config, db, holding
from ..analysis import locks, trailing
from ..data import feeds, prices, watch
from .costs import charges

INTRADAY_LEVERAGE = 1.0  # no borrowed money in TEST
FRESH = "Waiting for a fresh price"
SHUT = {"SELL": "Waiting: it is locked at its lower daily limit and hardly anybody buys", "BUY": "Waiting: it is locked at its upper daily limit and hardly anybody sells"}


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
    # Money from a short sale is owed back, and as much again is kept as margin.
    owed = db.one("SELECT COALESCE(SUM(-2*qty*avg),0) AS b FROM positions WHERE qty<0")["b"]
    return account()["cash"] - held - owed


def positions() -> list[dict]:
    return db.rows("SELECT * FROM positions ORDER BY opened")


def place(item: dict, side: str, qty: float, kind: str, limit: float | None, product: str, stop: float | None, target: float | None,
          plan: dict | None = None, short: bool = False, trail: bool = False) -> dict:
    """Queue an order. `item` comes from our own universe, not from the screen.
    `plan` is the holding period behind it. `short` sells what you do not own.
    `trail` lets the stop loss follow the best price."""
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
    if short and (side != "SELL" or product != "MIS"):
        raise OrderError("In India a share you do not own can only be sold short for the same day")
    if short:
        if stop is None or stop <= price:
            raise OrderError("A short sale needs a stop loss above the selling price")
        if target is not None and target >= price:
            raise OrderError("The target of a short sale must be below the selling price")
    with db.tx() as c:
        held = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,))
        cover = bool(held and held["qty"] < 0 and side == "BUY")
        if side == "BUY" and not cover:
            if stop is not None and stop >= price:
                raise OrderError("Stop loss must be below the buy price")
            if target is not None and target <= price:
                raise OrderError("Target must be above the buy price")
        if short:
            if held:
                raise OrderError("You already hold this. Close that position first")
            if db.one("SELECT id FROM orders WHERE symbol=? AND status='PENDING'", (symbol,)):
                raise OrderError("Another order for this is still waiting. Cancel it first")
            if len(positions()) >= config.get("max_open_positions"):
                raise OrderError("You are at your maximum number of open positions")
            value = qty * price
            blocked = value + charges(asset, "SELL", product, value)  # full value as margin, no borrowed money
            if blocked > available():
                raise OrderError("Not enough TEST cash to back this short sale")
        elif cover:
            waiting = db.one("SELECT COALESCE(SUM(qty),0) AS q FROM orders WHERE symbol=? AND side='BUY' AND status='PENDING'", (symbol,))["q"]
            if qty > -held["qty"] - waiting + 1e-9:
                raise OrderError("That is more than you sold short")
            product, blocked, short = held["product"], 0.0, True
        elif side == "SELL":
            waiting = db.one("SELECT COALESCE(SUM(qty),0) AS q FROM orders WHERE symbol=? AND side='SELL' AND status='PENDING'", (symbol,))["q"]
            if not held or qty > held["qty"] - waiting + 1e-9:
                raise OrderError("You do not hold that many. To sell first and buy back today, choose Short sale")
            product, blocked = held["product"], 0.0
        else:
            if held and held["product"] != product:
                raise OrderError("You already hold this with a different product type")
            if db.one("SELECT id FROM orders WHERE symbol=? AND side='SELL' AND short=1 AND status='PENDING'", (symbol,)):
                raise OrderError("A short sale of this is still waiting. Cancel it first")
            if not held and len(positions()) >= config.get("max_open_positions"):
                raise OrderError("You are at your maximum number of open positions")
            value = qty * price * (1 + (config.get("slippage_bps") / 1e4 if kind == "MARKET" else 0))
            blocked = value * (1.02 if kind == "MARKET" and asset != "mf" else 1) + charges(asset, "BUY", product, value)
            if blocked > available():
                raise OrderError("Not enough TEST cash for this order")
        cur = c.execute("INSERT INTO orders(symbol,name,kind,side,qty,type,price,product,stop,target,status,note,placed,blocked,plan,short,trail) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,'PENDING',?,?,?,?,?,?)",
                        (symbol, item["name"], asset, side, qty, kind, limit, product, stop, target, FRESH, time.time(), blocked,
                         json.dumps(plan) if plan and not cover else None, int(short), int(bool(trail and stop and not cover and (short or side == "BUY")))))
        order_id = cur.lastrowid
    return {"id": order_id, "status": "PENDING"}


def cancel(order_id: int) -> None:
    with db.tx() as c:
        done = c.execute("UPDATE orders SET status='CANCELLED', note='Cancelled by you', blocked=0, done=? WHERE id=? AND status='PENDING'",
                         (time.time(), order_id))
        if done.rowcount != 1:
            raise OrderError("That order is no longer pending")


def set_exits(symbol: str, stop: float | None, target: float | None, plan: dict | None = None, price: float | None = None, trail: bool | None = None) -> None:
    """Move the stop and target of a position, and restart its holding period when `plan` is given.
    `trail` switches the trailing stop. A stop you move yourself follows only the prices after that."""
    for level in (stop, target):
        if level is not None and (not math.isfinite(level) or level <= 0):
            raise OrderError("Not a valid price")
    with db.tx() as c:
        held = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,))
        if not held:
            raise OrderError("You do not hold that")
        short = held["qty"] < 0
        rides = bool(held["hit"]) and target == held["target"]  # past its target and held on: its stop may stand at the target or beyond
        if stop and target and not rides and (stop <= target if short else stop >= target):
            raise OrderError("The stop loss of a short sale must be above the target" if short else "Stop loss must be below the target")
        if price and plan:
            for level, name, hit in ((stop, "stop loss", price >= stop if short else price <= stop) if stop else (None, "", False),
                                     (target, "target", price <= target if short else price >= target) if target else (None, "", False)):
                if level and hit:
                    raise OrderError(f"The price has already reached this {name}. Reanalyze again")
        way, moved = -1 if short else 1, stop != held["stop"]
        first = stop if stop and way * stop < way * held["avg"] and (moved or not held["first_stop"]) else held["first_stop"]
        if trail and not (stop and first):
            raise OrderError("A trailing stop needs a stop loss first" if not stop else "A trailing stop needs a stop loss on the losing side of your entry price to start from")
        on = bool(stop and first) and bool(held["trail"] if trail is None else trail)
        best = None if moved or on and not held["trail"] else held["best"]
        c.execute("UPDATE positions SET stop=?, target=?, trail=?, first_stop=?, best=?, hit=? WHERE symbol=?", (stop, target, int(on), first, best, held["hit"] if rides else None, symbol))
        if plan:
            before = json.loads(held["plan"]) if held["plan"] else {}
            c.execute("UPDATE positions SET plan=? WHERE symbol=?", (json.dumps({**plan, "advised": plan.get("advised") or before.get("advised"), "start": time.time()}), symbol))


def _fill(order: dict, price: float, at: float) -> None:
    """Move cash and shares for one order, all or nothing."""
    qty, side, asset, product, symbol = order["qty"], order["side"], order["kind"], order["product"], order["symbol"]
    value = qty * price
    fee = charges(asset, side, product, value)
    with db.tx() as c:
        if db.one("SELECT status FROM orders WHERE id=?", (order["id"],))["status"] != "PENDING":
            return
        held, pnl = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,)), None
        if order["short"]:
            cover = side == "BUY"
            if held is None if cover else held is not None:
                c.execute("UPDATE orders SET status='REJECTED', note=?, blocked=0, done=? WHERE id=?", ("Position already closed" if cover else "You already hold this", at, order["id"]))
                return
            c.execute("UPDATE account SET cash=cash+? WHERE id=1", (-value - fee if cover else value - fee,))
            if not cover:
                c.execute("INSERT INTO positions(symbol,name,kind,product,qty,avg,stop,target,opened,checked,fees,plan,trail,first_stop,best) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (symbol, order["name"], asset, product, -qty, price, order["stop"], order["target"], at, at, fee, order["plan"], order["trail"], order["stop"], price))
            else:
                share = held["fees"] * qty / -held["qty"]
                pnl = qty * held["avg"] - value - fee - share
                if -held["qty"] - qty < 1e-6:
                    c.execute("DELETE FROM positions WHERE symbol=?", (symbol,))
                else:
                    c.execute("UPDATE positions SET qty=qty+?, fees=fees-? WHERE symbol=?", (qty, share, symbol))
        elif side == "BUY":
            if held and held["qty"] < 0:
                c.execute("UPDATE orders SET status='REJECTED', note='You sold this short. Buy it back first', blocked=0, done=? WHERE id=?", (at, order["id"]))
                return
            if value + fee > account()["cash"] + 0.01:
                c.execute("UPDATE orders SET status='REJECTED', note='Price moved: not enough cash', blocked=0, done=? WHERE id=?", (at, order["id"]))
                return
            c.execute("UPDATE account SET cash=cash-? WHERE id=1", (value + fee,))
            if held:
                total = held["qty"] + qty
                new = json.dumps({**json.loads(order["plan"]), "start": at}) if order["plan"] else None  # the clock restarts with the newer plan
                c.execute("UPDATE positions SET qty=?, avg=?, stop=COALESCE(?,stop), target=COALESCE(?,target), fees=fees+?, plan=COALESCE(?,plan), trail=CASE WHEN ? IS NULL THEN trail ELSE ? END, first_stop=COALESCE(?,first_stop), best=?, hit=CASE WHEN ? IS NULL THEN hit END WHERE symbol=?",
                          (total, (held["qty"] * held["avg"] + value) / total, order["stop"], order["target"], fee, new, order["stop"], order["trail"], order["stop"], price, order["target"], symbol))
            else:
                c.execute("INSERT INTO positions(symbol,name,kind,product,qty,avg,stop,target,opened,checked,fees,plan,trail,first_stop,best) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (symbol, order["name"], asset, product, qty, price, order["stop"], order["target"], at, at, fee, order["plan"], order["trail"], order["stop"], price))
        else:
            if not held or held["qty"] < 0 or qty > held["qty"] + 1e-9:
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
                  (price, fee, pnl, at, _said(order["note"]), order["id"]))


def _said(note: str) -> str:
    """The note of a filled order. One that had to wait at a daily limit says so."""
    why, waited = note.split(". Waiting")[0], "Waiting: it is locked" in note
    why = "Filled" if why.startswith("Waiting") else why
    return why + (", after waiting while it was locked" if waited else "")


def _hold_back(order: dict) -> None:
    """Say why an order at a daily limit is not filled."""
    text = SHUT[order["side"]]
    if text not in order["note"]:
        with db.tx() as c:
            c.execute("UPDATE orders SET note=? WHERE id=? AND status='PENDING'", (text if order["note"].startswith("Waiting") else f"{order['note']}. {text}", order["id"]))


def _exit(pos: dict, price: float, why: str, at: float, shut: bool = False) -> None:
    """Close a position. `shut`: nobody trades with us now, so the order waits instead."""
    short = pos["qty"] < 0
    side = "BUY" if short else "SELL"
    if shut and db.one("SELECT 1 AS x FROM orders WHERE symbol=? AND side=? AND status='PENDING' AND note LIKE ?", (pos["symbol"], side, f"%{SHUT[side]}")):
        return
    with db.tx() as c:
        c.execute("UPDATE orders SET status='CANCELLED', note='Replaced by automatic exit', done=? WHERE symbol=? AND side=? AND status='PENDING'",
                  (at, pos["symbol"], side))
        cur = c.execute("INSERT INTO orders(symbol,name,kind,side,qty,type,product,status,note,placed,short) VALUES(?,?,?,?,?,'MARKET',?,'PENDING',?,?,?)",
                        (pos["symbol"], pos["name"], pos["kind"], side, abs(pos["qty"]), pos["product"], f"{why}. {SHUT[side]}" if shut else why, at, int(short)))
        if shut:
            return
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
        if locks.stuck(q, o["side"], watch.band(o["symbol"])):
            _hold_back(o)
            continue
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
        over = pos["product"] == "MIS" and _day_over(pos)
        if not q or q.ts <= pos["checked"] and not over:
            continue
        way = -1 if pos["qty"] < 0 else 1  # a short sale gains when the price falls
        price = q.price * (1 - way * slip)
        if db.one("SELECT 1 AS x FROM orders WHERE symbol=? AND side=? AND status='PENDING' AND note LIKE '%. Waiting: %'", (pos["symbol"], "BUY" if way < 0 else "SELL")):
            continue  # its sale is already waiting for the share to trade freely
        shut = locks.stuck(q, "BUY" if way < 0 else "SELL", watch.band(pos["symbol"]))
        if pos["stop"] and way * q.price <= way * pos["stop"]:
            _exit(pos, price, _stopped(pos), q.ts, shut)
            events += 1
        elif pos["target"] and not pos["hit"] and way * q.price >= way * pos["target"]:
            if _rides(pos, q.ts):
                _save(_ride(pos, q.price, q.ts), pos, q.ts)
            else:
                _exit(pos, price, "Target hit", q.ts)
            events += 1
        elif pos["product"] == "MIS" and (over or _past_intraday_exit(pos, q.ts)):
            _exit(pos, price, "Intraday auto square-off", max(q.ts, pos["opened"]), shut)
            events += 1
        else:
            _checked(pos, q.ts, q.price)
    return events


def _follow(pos: dict, price: float) -> dict:
    """The position after `price` was reached: its best price, and its stop loss if that follows."""
    way = -1 if pos["qty"] < 0 else 1
    best = price if pos["best"] is None else way * max(way * pos["best"], way * price)
    start = 0.0 if pos["hit"] else config.get("trail_start")  # past its target it follows from the first rupee
    stop = trailing.follow(way, pos["avg"], pos["first_stop"], best, pos["stop"], start, config.get("trail_gap")) if pos["trail"] else pos["stop"]
    return {**pos, "best": best, "stop": round(stop, 2) if stop is not None and stop != pos["stop"] else pos["stop"]}


def _rides(pos: dict, at: float) -> bool:
    """A share that reaches its target early is held on instead of sold."""
    return config.get("ride") and pos["kind"] in ("equity", "etf") and holding.early(pos, at)


def _ride(pos: dict, price: float, at: float) -> dict:
    """The position after an early target: its stop loss stands at the target and follows from there."""
    way = -1 if pos["qty"] < 0 else 1
    stop = trailing.ride(way, pos["avg"], pos["first_stop"], price, pos["stop"], pos["target"], config.get("trail_gap"), config.get("ride_room"))
    return {**pos, "hit": at, "trail": 1, "best": price, "stop": round(stop, 2)}


def _checked(pos: dict, at: float, price: float) -> None:
    _save(_follow(pos, price), pos, at)


def _save(new: dict, pos: dict, at: float) -> None:
    with db.tx() as c:  # exits you changed in this very moment stay as you set them
        c.execute("UPDATE positions SET checked=?, best=?, stop=?, trail=?, hit=? WHERE symbol=? AND stop IS ? AND target IS ? AND trail=?",
                  (at, new["best"], new["stop"], new["trail"], new["hit"], pos["symbol"], pos["stop"], pos["target"], pos["trail"]))


def convert(symbol: str) -> None:
    """Turn shares bought for the same day into a delivery holding, as brokers do. Delivery costs
    more, so the difference is paid now. Its holding period is chosen afterwards."""
    with db.tx() as c:
        held = db.one("SELECT * FROM positions WHERE symbol=?", (symbol,))
        if not held or held["product"] != "MIS":
            raise OrderError("You hold no same-day trade in this")
        if held["qty"] < 0:
            raise OrderError("A short sale cannot be converted. In India it must be bought back the same day")
        if _day_over(held) or _past_intraday_exit(held, clock.now().timestamp()):
            raise OrderError("Too late to convert: same-day trades close at 3:15 pm")
        waiting = db.rows("SELECT * FROM orders WHERE symbol=? AND status='PENDING'", (symbol,))
        if any(o["side"] == "BUY" or "locked" in o["note"] for o in waiting):
            raise OrderError("An order for this is still waiting. Cancel it first")
        value = held["qty"] * held["avg"]
        more = charges(held["kind"], "BUY", "CNC", value) - charges(held["kind"], "BUY", "MIS", value)
        if more > available():
            raise OrderError("Not enough TEST cash for the higher charges of delivery")
        c.execute("UPDATE account SET cash=cash-? WHERE id=1", (more,))
        c.execute("UPDATE positions SET product='CNC', fees=fees+?, plan=NULL WHERE symbol=?", (more, symbol))
        c.execute("UPDATE orders SET product='CNC' WHERE symbol=? AND status='PENDING'", (symbol,))


def _stopped(pos: dict) -> str:
    way = -1 if pos["qty"] < 0 else 1
    if pos["hit"]:
        return "Target hit early and held on, then its stop hit"
    return "Trailing stop hit" if pos["trail"] and pos["first_stop"] and way * pos["stop"] > way * pos["first_stop"] else "Stop loss hit"


def _past_intraday_exit(pos: dict, ts: float) -> bool:
    opened, seen = datetime.fromtimestamp(pos["opened"], clock.IST), datetime.fromtimestamp(ts, clock.IST)
    return seen.date() > opened.date() or seen.time() >= clock.INTRADAY_EXIT


def _day_over(pos: dict) -> bool:
    """The market has closed on the day of a same-day trade. A share that did not trade after
    3:15 pm gives no new price to close it at, so it goes at its last one."""
    opened = datetime.fromtimestamp(pos["opened"], clock.IST)
    return opened.time() < clock.INTRADAY_EXIT and clock.now() >= opened.replace(hour=15, minute=31, second=0, microsecond=0)


def catch_up() -> int:
    """After the app was closed: replay the missed days so stops still count."""
    held = [p for p in positions() if p["kind"] in ("equity", "etf") and (p["stop"] or p["target"] or p["product"] == "MIS")]
    frames = prices.load([p["symbol"] for p in held]) if held else {}
    slip, events = config.get("slippage_bps") / 1e4, 0
    for pos in held:
        f = frames.get(pos["symbol"])
        if f is None:
            continue
        seen = datetime.fromtimestamp(pos["checked"], clock.IST)
        limits = locks.table(*(f[[k]] for k in ("open", "high", "low", "close")), np.array([np.nan if (b := watch.band(pos["symbol"])) is None else b]))
        shut = pd.Series(limits["up" if pos["qty"] < 0 else "down"][:, 0], f.index)  # days on which it could not be closed
        owed = db.one("SELECT * FROM orders WHERE symbol=? AND side=? AND status='PENDING' AND note LIKE '%. Waiting: %'", (pos["symbol"], "BUY" if pos["qty"] < 0 else "SELL"))
        if owed:  # it was already waiting when the app closed: it goes at the first price of the first free day
            events += _late(pos, owed["note"].split(". Waiting")[0], f[f.index.date > clock.day_of(owed["placed"])], shut, slip)
            continue
        if pos["product"] == "MIS":  # never carried overnight, so it left at the end of its own day
            opened = datetime.fromtimestamp(pos["opened"], clock.IST).date()
            bar = f[f.index.date == opened]
            if len(bar) and clock.now() >= datetime(opened.year, opened.month, opened.day, 15, 30, tzinfo=clock.IST):
                way = -1 if pos["qty"] < 0 else 1
                close = float(bar["close"].iloc[0])
                stopped = bool(pos["stop"]) and way * close <= way * pos["stop"]
                at = datetime(opened.year, opened.month, opened.day, 15, 15, tzinfo=clock.IST).timestamp()
                if shut[bar.index[0]]:
                    _late(pos, f"{_stopped(pos)} while the app was closed" if stopped else "Its day ended", f[f.index.date > opened], shut, slip, max(at, pos["opened"]))
                    events += 1
                    continue
                _exit(pos, (pos["stop"] if stopped else close) * (1 - way * slip), f"{_stopped(pos)} while the app was closed" if stopped else "Closed at the end of its day while the app was closed",
                      max(at, pos["opened"]))
                events += 1
            continue
        # The day last checked is skipped: we cannot tell which part of its range came after.
        for day, bar in f[f.index.date > seen.date()].iterrows():
            at = datetime(day.year, day.month, day.day, 15, 30, tzinfo=clock.IST).timestamp()
            if pos["stop"] and bar["low"] <= pos["stop"] and shut[day]:
                _late(pos, f"{_stopped(pos)} while the app was closed", f[f.index > day], shut, slip, at)
            elif pos["stop"] and bar["low"] <= pos["stop"]:
                _exit(pos, min(pos["stop"], bar["open"]) * (1 - slip), f"{_stopped(pos)} while the app was closed", at)
            elif pos["target"] and not pos["hit"] and bar["high"] >= pos["target"] and bar["close"] > pos["target"] and _rides(pos, at):
                pos = _ride(pos, float(bar["high"]), at)  # a day that closed below its target was sold there
                continue
            elif pos["target"] and not pos["hit"] and bar["high"] >= pos["target"]:
                _exit(pos, max(pos["target"], bar["open"]) * (1 - slip), "Target hit while the app was closed", at)
            else:  # a day does not tell what came first, so its best price moves the stop from the next day on
                pos = _follow(pos, float(bar["high"]))
                continue
            events += 1
            break
        else:
            if len(f) and f.index[-1].date() > seen.date():
                last = f.index[-1]
                at = datetime(last.year, last.month, last.day, 15, 30, tzinfo=clock.IST).timestamp()
                with db.tx() as c:
                    c.execute("UPDATE positions SET checked=?, best=?, stop=?, trail=?, hit=? WHERE symbol=?", (at, pos["best"], pos["stop"], pos["trail"], pos["hit"], pos["symbol"]))
    return events


def _late(pos: dict, why: str, later: pd.DataFrame, shut: pd.Series, slip: float, since: float | None = None) -> int:
    """Close a position at the first price of the first day on which it was free to trade. While
    there is none, the order waits. Returns how many were closed."""
    way = -1 if pos["qty"] < 0 else 1
    for day, bar in later.iterrows():
        if not shut[day]:
            _exit(pos, bar["open"] * (1 - way * slip), f"{why}. It was locked, so it was closed on the next free day", datetime(day.year, day.month, day.day, 9, 15, tzinfo=clock.IST).timestamp())
            return 1
    if since is not None:
        _exit(pos, 0.0, why, since, True)
    return 0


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
                    "pnl_pct": (-1 if p["qty"] < 0 else 1) * 100 * (price / p["avg"] - 1), "plan": holding.describe(p["plan"], p["opened"]),
                    "trail_from": p["avg"] + config.get("trail_start") * (p["avg"] - p["first_stop"]) if p["trail"] and p["first_stop"] else None,
                    "day_pct": 100 * (price / q.prev_close - 1) if q and q.prev_close else None})
    total = acct["cash"] + value
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO equity VALUES(?,?)", (clock.now().date().isoformat(), total))
    closed = db.rows("SELECT pnl FROM orders WHERE status='FILLED' AND pnl IS NOT NULL")
    wins = [r["pnl"] for r in closed if r["pnl"] > 0]
    return {"cash": acct["cash"], "available": available(), "start": acct["start"], "holdings": value, "total": total, "pnl": total - acct["start"],
            "positions": out, "closed": len(closed), "wins": len(wins), "realised": sum(r["pnl"] for r in closed),
            "curve": db.rows("SELECT day, value FROM equity ORDER BY day")}

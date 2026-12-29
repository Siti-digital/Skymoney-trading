"""A monthly momentum portfolio with its own virtual money, for TEST only.

It follows rule A of docs/experiments.md to the letter: every 21 sessions hold,
in equal amounts, the 20 stocks that rose most over a year, leaving out the
latest month. The choice is made by the same function the backtest uses.

Nothing here can reach a broker. Each section has its own pot, apart from the
main TEST account, so the rule's record stays clean.
"""

from __future__ import annotations

import json
import math
import time
from datetime import date, datetime

import pandas as pd

from . import clock, config, db
from .analysis import locks
from .backtest import strongest
from .broker.costs import charges
from .data import feeds, prices, universe, watch

GROUPS = {"small": 250, "mid": 150}  # the sizes that were tested; large caps failed the test
MOST, EVERY = 20, 21
PATIENCE = 5 * 86400  # give up on an order after this long
changed = time.time()  # tells the screen to redraw


def _touch() -> None:
    global changed
    changed = time.time()


def pot(segment: str) -> dict | None:
    return db.one("SELECT * FROM mom_pot WHERE segment=?", (segment,))


def lots(segment: str) -> list[dict]:
    return db.rows("SELECT * FROM mom_lots WHERE segment=? ORDER BY symbol", (segment,))


def waiting(segment: str) -> list[dict]:
    return db.rows("SELECT * FROM mom_orders WHERE segment=? AND status='PENDING' ORDER BY id", (segment,))


_seen: tuple = (0.0, None)


def nifty() -> pd.Series:
    """NIFTY closes, one a session. Yahoo can run days late, so this uses the same
    calendar as the stock lists, which is topped up from NSE."""
    global _seen
    if _seen[1] is None or time.time() - _seen[0] > 600:
        _seen = (time.time(), prices.load_panel(["RELIANCE"]).index)
    return _seen[1]


def sessions_since(day: str) -> int:
    return int((nifty().index > pd.Timestamp(day)).sum())


# ---------- choosing ----------

def choose(segment: str, held: list[str], progress=None) -> tuple[prices.Panel, list[dict]]:
    """Today's list for a section, strongest first, and the prices behind it."""
    items = {i["symbol"]: i for i in universe.pick(segment, GROUPS[segment])[0]}
    p = prices.load_panel(list(dict.fromkeys([*items, *held])), progress=progress)
    p.member = pd.DataFrame({s: [s in items] * len(p.close) for s in p.symbols}, index=p.close.index)
    if len(p.close) <= 252:
        raise RuntimeError("Not enough price history to rank these stocks")
    rise = p.close.shift(21).iloc[-1] / p.close.shift(252).iloc[-1] - 1
    found = [p.symbols[j] for j in strongest(p, MOST)(len(p.close))]
    if len(found) < 10:
        raise RuntimeError("Too few stocks have a full year of prices. Try again later")
    return p, [{"symbol": s, "name": items[s]["name"], "sector": items[s].get("sector", ""), "rise": round(100 * float(rise[s]), 1)} for s in found]


def update(segment: str, progress=None) -> None:
    """Start the pot, or make this month's changes. Orders wait for fresh prices."""
    now = pot(segment)
    if now:
        if waiting(segment):
            raise RuntimeError("Orders from the last change are still waiting")
        left = EVERY - sessions_since(now["checked"])
        if left > 0:
            raise RuntimeError(f"The next change is due in {left} trading day{'s' if left > 1 else ''}")
        settle(segment, prices.load([x["symbol"] for x in lots(segment)]))
    held = {x["symbol"]: x for x in lots(segment)}
    p, picks = choose(segment, list(held), progress)
    last, day = p.close.ffill().iloc[-1], p.close.index[-1].date().isoformat()
    price = {s: float(last[s]) if s in last and last[s] > 0 else held[s]["last_close"] for s in {*held, *(x["symbol"] for x in picks)}}
    start = config.get("test_capital")
    cash = now["cash"] if now else start
    share = (cash + sum(x["qty"] * price[s] for s, x in held.items())) * 0.995 / len(picks)  # leaves room for costs
    names, orders = {x["symbol"]: x["name"] for x in picks}, []
    for s in {**held, **names}:
        have = held[s]["qty"] if s in held else 0
        change = (int(share / price[s]) if s in names else 0) - have
        # Leave holdings that are already within a tenth of their share, as the backtest does.
        if change and (s not in names or abs(change) * price[s] > 0.1 * share):
            orders.append((segment, s, names.get(s) or held[s]["name"], "BUY" if change > 0 else "SELL", abs(change), price[s], day, time.time()))
    with db.tx() as c:
        if not now:
            c.execute("INSERT INTO mom_pot VALUES(?,?,?,?,?,?)", (segment, start, start, time.time(), day, json.dumps(picks)))
            c.execute("INSERT OR REPLACE INTO mom_days VALUES(?,?,?,?)", (segment, day, start, float(p.index.iloc[-1])))
        else:
            c.execute("UPDATE mom_pot SET checked=?, picks=? WHERE segment=?", (day, json.dumps(picks), segment))
        c.executemany("INSERT INTO mom_orders(segment,symbol,name,side,qty,ref,ref_day,status,note,placed) VALUES(?,?,?,?,?,?,?,'PENDING','',?)", orders)
    _touch()


def reset(segment: str) -> None:
    with db.tx() as c:
        for table in ("mom_pot", "mom_lots", "mom_orders", "mom_days"):
            c.execute(f"DELETE FROM {table} WHERE segment=?", (segment,))  # noqa: S608  # nosec B608 - fixed names above
    _touch()


# ---------- filling ----------

def _done(order: dict, status: str, note: str, at: float) -> None:
    with db.tx() as c:
        c.execute("UPDATE mom_orders SET status=?, note=?, done=? WHERE id=? AND status='PENDING'", (status, note, at, order["id"]))


def _fill(o: dict, price: float, at: float, selling: bool) -> bool:
    """Move cash and shares for one order. False means it must keep waiting."""
    with db.tx() as c:
        now = pot(o["segment"])
        if not now or not db.one("SELECT id FROM mom_orders WHERE id=? AND status='PENDING'", (o["id"],)):
            return False
        key = (o["segment"], o["symbol"])
        held, qty, pnl = db.one("SELECT * FROM mom_lots WHERE segment=? AND symbol=?", key), o["qty"], None
        if o["side"] == "BUY":
            cost = lambda n: n * price + charges("equity", "BUY", "CNC", n * price)  # noqa: E731
            if cost(qty) > now["cash"]:
                if selling:  # money from this month's sales is still to come
                    return False
                qty = math.floor(now["cash"] / (price * 1.0015))
            if qty < 1:
                _done(o, "CANCELLED", "Not enough cash left in this pot", at)
                return True
            fee = cost(qty) - qty * price
            c.execute("UPDATE mom_pot SET cash=cash-? WHERE segment=?", (qty * price + fee, o["segment"]))
            if held:
                total = held["qty"] + qty
                c.execute("UPDATE mom_lots SET qty=?, avg=?, fees=fees+? WHERE segment=? AND symbol=?",
                          (total, (held["qty"] * held["avg"] + qty * price) / total, fee, *key))
            else:
                c.execute("INSERT INTO mom_lots VALUES(?,?,?,?,?,?,?,?,?)", (*key, o["name"], qty, price, fee, at, o["ref"], o["ref_day"]))
        else:
            qty = min(qty, held["qty"]) if held else 0
            if not qty:
                _done(o, "CANCELLED", "No longer held", at)
                return True
            fee, share = charges("equity", "SELL", "CNC", qty * price), held["fees"] * qty / held["qty"]
            pnl = qty * (price - held["avg"]) - fee - share
            c.execute("UPDATE mom_pot SET cash=cash+? WHERE segment=?", (qty * price - fee, o["segment"]))
            c.execute("UPDATE mom_lots SET qty=qty-?, fees=fees-? WHERE segment=? AND symbol=?", (qty, share, *key))
            c.execute("DELETE FROM mom_lots WHERE segment=? AND symbol=? AND qty<=0", key)
        c.execute("UPDATE mom_orders SET status='FILLED', qty=?, fill=?, fees=?, pnl=?, done=? WHERE id=?", (qty, price, fee, pnl, at, o["id"]))
    return True


def step(lookup) -> int:
    """Fill waiting orders at prices that traded after the order. Returns how many."""
    todo = [o for s in GROUPS for o in waiting(s)]
    if not todo:
        return 0
    items = {s: i for s in {o["symbol"] for o in todo} if (i := lookup(s))}
    live, slip, count = feeds.quotes(list(items.values())), config.get("slippage_bps") / 1e4, 0
    book_known = feeds.active().realtime
    for o in sorted(todo, key=lambda o: (o["side"] == "BUY", o["id"])):  # sales first
        q, up = live.get(o["symbol"]), o["side"] == "BUY"
        if not q or q.ts <= o["placed"]:
            if time.time() - o["placed"] > PATIENCE:
                _done(o, "CANCELLED", "No fresh price for five days", time.time())
                count += 1
            continue
        if not 0.8 < (q.prev_close or q.price) / o["ref"] < 1.25:
            _done(o, "CANCELLED", "The price moved too far, or the share was split", q.ts)
            count += 1
            continue
        if locks.now(q, watch.band(o["symbol"])) == ("up" if up else "down"):
            if time.time() - o["placed"] > PATIENCE:
                _done(o, "CANCELLED", "Locked at its daily limit for five days", q.ts)
                count += 1
            continue  # nobody is on the other side
        book = (q.asks if up else q.bids) if book_known else []
        price = (max if up else min)(q.price, book[0][0]) if book else q.price
        selling = any(x["side"] == "SELL" for x in waiting(o["segment"]))
        count += _fill(o, price * (1 + slip if up else 1 - slip), q.ts, selling)
    if count:
        _touch()
    return count


# ---------- between changes ----------

def settle(segment: str, frames: dict[str, pd.DataFrame]) -> None:
    """Apply splits, bonuses and dividends since the last look. A price history
    that has been rescaled shows a different close for a day already recorded."""
    for x in lots(segment):
        f = frames.get(x["symbol"])
        if f is None or not len(f):
            continue
        paid, f = prices._dividends(f), prices._join_events(f)
        then = f["close"][f.index <= pd.Timestamp(x["last_day"])]
        if not len(then) or f.index[-1] <= then.index[-1]:
            continue
        factor = x["last_close"] / float(then.iloc[-1])
        factor = factor if abs(factor - 1) > 0.03 else 1.0
        last, exact = float(f["close"].iloc[-1]), x["qty"] * factor
        qty = math.floor(exact + 0.01)
        bought = pd.Timestamp(datetime.fromtimestamp(x["opened"], clock.IST).date())
        cash = max(0.0, exact - qty) * last + qty * float(paid[(f.index > pd.Timestamp(x["last_day"])) & (f.index > bought)].sum())
        with db.tx() as c:
            c.execute("UPDATE mom_pot SET cash=cash+? WHERE segment=?", (cash, segment))
            c.execute("UPDATE mom_lots SET qty=?, avg=?, last_close=?, last_day=? WHERE segment=? AND symbol=?",
                      (qty, x["avg"] / factor, last, f.index[-1].date().isoformat(), segment, x["symbol"]))
            c.execute("DELETE FROM mom_lots WHERE segment=? AND symbol=? AND qty<=0", (segment, x["symbol"]))


def daily() -> list[str]:
    """Once a day: corporate events, closing values, and whether a change is due."""
    notes = []
    for segment in GROUPS:
        now = pot(segment)
        if not now:
            continue
        settle(segment, prices.load([x["symbol"] for x in lots(segment)]))
        held, cash = lots(segment), pot(segment)["cash"]
        p = prices.load_panel(["RELIANCE", *(x["symbol"] for x in held)])
        close = p.close.ffill()
        done = db.one("SELECT MAX(day) AS d FROM mom_days WHERE segment=?", (segment,))["d"]
        with db.tx() as c:
            for day, level in p.index[p.index.index > pd.Timestamp(done)].items():
                value = cash
                for x in held:
                    last = float(close.at[day, x["symbol"]]) if x["symbol"] in close else 0.0
                    value += x["qty"] * (last if last > 0 else x["last_close"])
                c.execute("INSERT OR REPLACE INTO mom_days VALUES(?,?,?,?)", (segment, day.date().isoformat(), value, float(level)))
        if sessions_since(now["checked"]) >= EVERY and not waiting(segment):
            notes.append(f"Momentum: this month's {segment}-cap changes are due")
    _touch()
    return notes


def view(segment: str, lookup) -> dict:
    now = pot(segment)
    if not now:
        return {"segment": segment, "started": False, "capital": config.get("test_capital"), "group": GROUPS[segment], "most": MOST}
    held, items, out, value = lots(segment), {}, [], 0.0
    for x in held:
        items[x["symbol"]] = lookup(x["symbol"])
    live = feeds.quotes([i for i in items.values() if i]) if held else {}
    picks = json.loads(now["picks"])
    rank = {x["symbol"]: n + 1 for n, x in enumerate(picks)}
    for x in held:
        q = live.get(x["symbol"])
        price = q.price if q and 0.5 < q.price / x["last_close"] < 2 else x["last_close"]  # a split not applied yet looks like a crash
        worth = x["qty"] * price
        value += worth
        out.append({"symbol": x["symbol"], "name": x["name"], "qty": x["qty"], "avg": x["avg"], "price": price, "value": worth, "rank": rank.get(x["symbol"]),
                    "pnl": worth - x["qty"] * x["avg"] - x["fees"], "pnl_pct": 100 * (price / x["avg"] - 1)})
    days, total = db.rows("SELECT day, value, nifty FROM mom_days WHERE segment=? ORDER BY day", (segment,)), now["cash"] + value
    peak = max([total, *(d["value"] for d in days)])
    level = float(nifty().iloc[-1])
    left = max(0, EVERY - sessions_since(now["checked"]))
    return {"segment": segment, "started": True, "group": GROUPS[segment], "most": MOST, "start": now["start"], "cash": now["cash"], "total": total, "pnl": total - now["start"],
            "nifty_pct": 100 * (level / days[0]["nifty"] - 1), "fall": 100 * (total / peak - 1), "checked": now["checked"],
            "since": date.fromisoformat(days[0]["day"]).isoformat(), "left": left, "picks": picks, "lots": sorted(out, key=lambda x: x["rank"] or 99),
            "waiting": waiting(segment), "curve": [[d["day"], d["value"], now["start"] * d["nifty"] / days[0]["nifty"]] for d in days],
            "history": db.rows("SELECT * FROM mom_orders WHERE segment=? AND status!='PENDING' ORDER BY id DESC LIMIT 100", (segment,))}

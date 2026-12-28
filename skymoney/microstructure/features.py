"""Arithmetic on one picture of the order book. Nothing here remembers or fetches anything.

Research behind the limits (docs/market-microstructure.md): what a book says about the next
price fades within seconds to minutes, so it can improve an entry but not pick a share.
"""

from __future__ import annotations

import math

OLD = 15.0  # seconds after which a book says nothing about now
LAG = 30.0  # and the most it may have been on its way from the exchange
THIN = 2.0  # the shares on offer near the price should be at least this many times the order
JUMP = 60.0  # basis points the middle price may move between two looks


def problem(q, now: float) -> str:
    """Why this book cannot be used, or "". Missing levels are never guessed."""
    if q is None:
        return "No price has arrived"
    if not q.bids and not q.asks:
        return "This price source sent no order book"
    if not q.asks:
        return "Nobody is offering shares for sale right now"
    if not q.bids:
        return "Nobody is offering to buy right now"
    for side, way in ((q.bids, -1), (q.asks, 1)):
        for level in side:
            if len(level) < 2 or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in level[:2]):
                return "The order book has a level that makes no sense"
        if any(way * (b[0] - a[0]) <= 0 for a, b in zip(side, side[1:])):
            return "The order book's prices are out of order"
    if q.bids[0][0] >= q.asks[0][0]:
        return "The best buying price is not below the best selling price, so this picture is wrong"
    if not q.got or now - q.got > OLD or q.book_ts and q.got - q.book_ts > LAG:
        return "The order book is too old to use"
    if q.book_ts and q.book_ts - q.got > LAG:
        return "This computer's clock differs from the exchange's, so the age of prices is unknown"
    return ""


def measure(q) -> dict:
    """The standard measures of a book that has passed `problem`."""
    (bid, bid_qty), (ask, ask_qty) = q.bids[0][:2], q.asks[0][:2]
    bids, asks = sum(x[1] for x in q.bids[:5]), sum(x[1] for x in q.asks[:5])
    mid = (bid + ask) / 2
    return {"bid": bid, "ask": ask, "bid_qty": bid_qty, "ask_qty": ask_qty, "mid": mid, "spread": ask - bid, "spread_bps": 1e4 * (ask - bid) / mid,
            "lean_best": (bid_qty - ask_qty) / (bid_qty + ask_qty), "lean_five": (bids - asks) / (bids + asks),
            "micro": (ask * bid_qty + bid * ask_qty) / (bid_qty + ask_qty), "bids": bids, "asks": asks,
            "bid_value": sum(p * n for p, n, *_ in q.bids[:5]), "ask_value": sum(p * n for p, n, *_ in q.asks[:5]), "levels": min(len(q.bids), len(q.asks), 5)}


def change(now: dict, before: dict | None) -> dict | None:
    """Since the picture before. `pressure` compares displayed shares only: orders that were
    cancelled look the same as orders that traded, so this is not order flow."""
    if not before:
        return None
    shown = now["bids"] + now["asks"] + before["bids"] + before["asks"]
    return {"mid_bps": 1e4 * (now["mid"] / before["mid"] - 1), "spread_bps": now["spread_bps"] - before["spread_bps"],
            "bid_depth_pct": 100 * (now["bids"] / before["bids"] - 1), "ask_depth_pct": 100 * (now["asks"] / before["asks"] - 1),
            "pressure": 2 * ((now["bids"] - before["bids"]) - (now["asks"] - before["asks"])) / shown}


def walk(levels: list, qty: float) -> dict:
    """What `qty` shares would cost if taken from these levels, best price first."""
    left, paid, worst = float(qty), 0.0, None
    for price, there, *_ in levels:
        take = min(left, there)
        if take > 0:
            paid, left, worst = paid + take * price, left - take, price
    got = qty - left
    return {"filled": got, "missing": left, "average": paid / got if got > 0 else None, "worst": worst}


def rank(value: float, history: list[float]) -> float | None:
    """The share of earlier values below this one, in %. None until there are enough of them."""
    return 100 * sum(1 for x in history if x < value) / len(history) if len(history) >= 30 else None


def ready(q, side: str, qty: float, limit: float, now: float, usual: dict | None, before: dict | None, widest: float) -> tuple[bool, str]:
    """Is this a fair moment to send an approved order? (yes, or not and why).
    It can only delay an order the user approved. It never suggests one."""
    if why := problem(q, now):
        return False, why
    m, buy = measure(q), side == "BUY"
    if m["spread_bps"] > widest:
        return False, f"The gap between buyers and sellers is {m['spread_bps'] / 100:.2f}%, wider than your limit of {widest / 100:.2f}%"
    if usual and usual["n"] >= 30 and m["spread_bps"] > max(2 * usual["spread"], usual["spread_high"]):
        return False, f"The gap between buyers and sellers is {m['spread_bps'] / 100:.2f}%, much wider than its usual {usual['spread'] / 100:.2f}%"
    moved = change(m, before)
    if moved and abs(moved["mid_bps"]) > JUMP:
        return False, "The price has just jumped. Waiting for it to settle"
    near = [x for x in (q.asks if buy else q.bids)[:5] if (x[0] <= limit + 1e-9 if buy else x[0] >= limit - 1e-9)]
    if not near:
        return False, "No shares are offered inside the approved price range" if buy else "Nobody is offering to buy inside the approved price range"
    shown = sum(x[1] for x in near)
    if shown < THIN * qty:
        return False, f"Only {shown:,.0f} shares are {'on offer' if buy else 'wanted'} near the price, too few for your {qty:,.0f}"
    return True, ""


def notes(m: dict, usual: dict | None, moved: dict | None) -> list[str]:
    """What the numbers mean, in words that claim no more than they show."""
    out = []
    if usual and usual["n"] >= 30:
        times = m["spread_bps"] / usual["spread"] if usual["spread"] else 1.0
        out.append(f"The gap is {times:.1f} times its usual size, so trading now costs more than normal" if times >= 1.5 else "The gap is about as wide as usual" if times > 0.7 else "The gap is narrower than usual, so trading now is cheap for this share")
        if min(m["bid_value"], m["ask_value"]) < 0.4 * usual["depth"]:
            out.append("Fewer shares are on show than usual, so a large order would move the price")
    if m["lean_best"] * m["lean_five"] < 0 and min(abs(m["lean_best"]), abs(m["lean_five"])) > 0.1:
        out.append("The best prices lean one way and the next levels the other: mixed evidence")
    if moved:
        if abs(moved["pressure"]) > 0.15:
            out.append(f"Since the last look, displayed {'buying' if moved['pressure'] > 0 else 'selling'} orders grew more than the other side")
        if moved["spread_bps"] > 5:
            out.append("The gap has just widened")
    return out

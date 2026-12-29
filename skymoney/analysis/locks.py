"""Shares locked at a daily price limit, where nobody is on the other side.

Most shares may move only 2, 5, 10 or 20% a day. At the lower limit everybody sells and hardly
anybody buys, so a stop loss does not help. At the upper limit it is the other way round.

A finished day counts as locked when
  - it had one single price, after a clear move, or
  - it closed at its low (or high) after a move as large as a daily limit.
A single price without a clear move only means that hardly anybody traded.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LIMITS = (0.05, 0.10, 0.20)
CLEAR = 0.015  # a move smaller than this is no lock, also for shares that may move only 2%
AFTER = 5  # trading days without a Buy after a lower lock (diary, test 15)
AFTER_UP = 1  # 1: only while it is locked at the upper limit, so the newest day alone counts
HAIR = 1e-4  # prices this close are the same


def _at_limit(move: np.ndarray, before: np.ndarray, least: np.ndarray | float) -> np.ndarray:
    """Is a move, without its sign, as large as a daily limit? Limits are rounded to a tick, which matters for cheap shares."""
    near = 0.0015 + 0.05 / np.maximum(before, 1.0) * (before >= 250) + 0.01 / np.maximum(before, 0.01) * (before < 250)
    return np.any([(np.abs(move - x) <= near) & (x >= least - 1e-9) for x in LIMITS], axis=0) | (least > 0) & (np.abs(move - least) <= near)


def _back(flag: np.ndarray, days: int) -> np.ndarray:
    """True on every row where the flag was up in the newest `days` rows, that row included."""
    out = flag.copy()
    for k in range(1, days):
        out[k:] |= flag[:-k]
    return out


def no_buy(t: dict[str, np.ndarray], after: int = AFTER, after_up: int = AFTER_UP) -> np.ndarray:
    """As known on the evening of each row: shares not to be bought the next morning."""
    return (_back(t["down"], after) if after else np.zeros_like(t["down"])) | (_back(t["up"], after_up) if after_up else False)


def table(open_, high, low, close, bands: np.ndarray | None = None) -> dict[str, np.ndarray]:
    """For tables of days x shares: `down` and `up` mark locked days, `stuck_down` and
    `stuck_up` those with one price all day, when no order got through, and `quiet` a single
    price with no clear move. `full` is an open already at the upper limit, where a Buy at the
    open would not be filled. `bands` are today's limits in %, 0 for none: a share with a limit
    of 20% did not lock by falling 5%."""
    o, h, l, c = (np.asarray(x, dtype=float) for x in (open_, high, low, close))
    before = np.vstack([np.full((1, c.shape[1]), np.nan), c[:-1]])
    least = 0.0 if bands is None else np.where(bands == 0, 9.0, np.nan_to_num(bands, nan=0.0) / 100)  # no fixed limit: only the single price can show it
    with np.errstate(invalid="ignore", divide="ignore"):
        move, first = c / before - 1, o / before - 1
        single = h - l <= HAIR * c
        out = {"stuck_down": single & (move <= -CLEAR), "stuck_up": single & (move >= CLEAR), "quiet": single & (np.abs(move) < CLEAR)}
        out["down"] = out["stuck_down"] | (c - l <= HAIR * c) & (move < 0) & _at_limit(-move, before, least)
        out["up"] = out["stuck_up"] | (h - c <= HAIR * c) & (move > 0) & _at_limit(move, before, least)
        out["full"] = out["stuck_up"] | (h - o <= HAIR * o) & (first > 0) & _at_limit(first, before, least)
    return out


def recent(p, bands: dict[str, float | None] | None = None, days: int = AFTER) -> dict[str, dict]:
    """{symbol: {down, ago, up, quiet}} from the newest rows. `down` is the date of the last
    lower lock within `days` trading days and `ago` how long since (0: the newest day). `up`:
    the newest day ended locked at the top."""
    tail = [x.iloc[-(days + 2):] for x in (p.open, p.high, p.low, p.close)]
    known = np.array([np.nan if (b := (bands or {}).get(s)) is None else b for s in tail[3].columns], dtype=float)
    t, dates = table(*tail, known), tail[3].index
    out = {}
    for j, s in enumerate(tail[3].columns):
        down = np.flatnonzero(t["down"][1:, j]) + 1
        ago = len(dates) - 1 - int(down[-1]) if len(down) else None
        if ago is not None and ago >= days:
            ago = None
        out[s] = {"down": dates[-1 - ago].date().isoformat() if ago is not None else None, "ago": ago, "up": bool(t["up"][-1, j]), "quiet": int(t["quiet"][1:, j].sum())}
    return out


def now(q, band: float | None = None) -> str:
    """"down" or "up" when a live or delayed price stands at the day's limit, else "". The
    exchange's own limits come with live prices. Free prices lack them, so there they are
    worked out from NSE's list, or seen from a day with one single price."""
    if not q or q.price <= 0:
        return ""
    if q.upper or q.lower:
        return "up" if q.upper and q.price >= q.upper - 1e-6 else "down" if q.lower and q.price <= q.lower + 1e-6 else ""
    if q.prev_close <= 0:
        return ""
    move = q.price / q.prev_close - 1
    if band:
        tick = 0.01 if q.prev_close < 250 else 0.05
        return "up" if q.price >= q.prev_close * (1 + band / 100) - tick else "down" if q.price <= q.prev_close * (1 - band / 100) + tick else ""
    if band is None and q.high > 0 and q.high - q.low <= HAIR * q.price and abs(move) >= CLEAR:
        return "up" if move > 0 else "down"
    return ""


def about(found: dict | None, live: str | None) -> dict:
    """The lock of one share in words. `found` comes from recent(), `live` from now(), or None when
    there is no newer price than the last finished day."""
    found = found or {"down": None, "ago": None, "up": False, "quiet": 0}
    state = live if live is not None else "up" if found["up"] else "down" if found["ago"] == 0 else ""
    why = ""
    if live == "down":
        why = f"It is locked at its lower daily limit: many sell and hardly anybody buys, so you could hardly get out again and a stop loss does not help. No Buy until {AFTER} trading days after the last such day"
    elif found["down"]:
        why = f"It was locked at its lower daily limit on {pd.Timestamp(found['down']):%d %B}, when it could hardly be sold. No Buy until {AFTER} trading days after that"
    elif state == "up":
        why = "It is locked at its upper daily limit: many buy and hardly anybody sells, so an order would hardly be filled. No Buy while it is locked"
    return {"now": state, "down": found["down"], "quiet": found["quiet"], "why": why}


def stuck(q, side: str, band: float | None = None) -> bool:
    """Would an order of this side find nobody to trade with? At the limit, unless the order book shows somebody."""
    return now(q, band) == ("down" if side == "SELL" else "up") and not (q.bids if side == "SELL" else q.asks)

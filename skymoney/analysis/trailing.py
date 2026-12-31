"""A trailing stop loss: it follows the best price of a trade and never moves back.

Distances are counted in R, the distance from the entry price to the first stop loss, so
the rule fits calm and wild shares alike. Nothing happens until the trade is `start` R in
profit. From then on the stop stays `gap` R behind the best price reached. With 1 and 0.5,
a share bought at 100 with its stop at 98 gets a stop of 101 as soon as it touches 102.
"""

from __future__ import annotations


def follow(way: int, entry: float, first: float | None, best: float | None, stop: float | None, start: float, gap: float) -> float | None:
    """The stop loss after `best`. `way` is 1 for shares you own and -1 for a short sale."""
    risk = way * (entry - first) if first else 0.0
    if best is None or stop is None or not risk > 0 or not gap > 0 or way * (best - entry) < start * risk - 1e-9:
        return stop
    return way * max(way * stop, way * best - gap * risk)


def line(entry: float, first: float | None, far: float) -> float | None:
    """The emergency line of a stop loss that counts only at the closing price: `far` R below the
    entry, and it sells at once. None if there is no such line, and then the stop counts at once."""
    risk = entry - first if first else 0.0
    price = entry - far * risk
    return round(price, 2) if risk > 0 and price > 0 else None


EARLY = 0.5  # a target counts as reached early in the first half of the planned time


def early(passed: float, planned: float) -> bool:
    return passed < EARLY * planned


def ride(way: int, entry: float, first: float | None, best: float, stop: float | None, target: float, gap: float, room: float = 0.0) -> float:
    """The stop loss of a trade that is held on after its target: it begins at the target, or
    `room` before it, and follows the best price from there."""
    risk = max(0.0, way * (entry - first)) if first else 0.0
    return way * max(way * target - room * risk, way * best - gap * risk if risk else way * target, way * stop if stop is not None else -float("inf"))

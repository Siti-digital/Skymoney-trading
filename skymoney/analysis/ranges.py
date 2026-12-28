"""Which candles the strategies read for each holding time.

A 14-candle RSI on daily candles looks back three weeks, and on 15-minute candles half a
day. So the same strategy can say buy for six months and sell for tomorrow, and both can be
right. Each range uses candles small enough to put about a hundred of them on its chart,
and its votes are judged on what the price did over that same time.

The 6 month range is the engine as it was tested on 19 years (docs/experiments.md). The
shorter ones have weeks to three years of candles behind them, and much weaker evidence.
"""

from __future__ import annotations

from dataclasses import dataclass

from .plan import EVERY, FAMILY


@dataclass(frozen=True)
class Range:
    key: str
    label: str
    minutes: int  # one candle. 0 means daily
    per_day: int  # candles in a session
    days: int  # trading days ahead that its votes are judged on
    style: str
    periods: tuple[str, ...]  # holding times it speaks for
    candle: str

    @property
    def ahead(self) -> int:
        """The same time ahead, in candles."""
        return self.days * self.per_day

    @property
    def next(self) -> str:
        """As in "the next ..."."""
        return {1: "trading day", 5: "5 trading days"}.get(self.days, self.label.removeprefix("1 "))


LONG = "6M"
RANGES = {r.key: r for r in (
    Range("1D", "1 day", 15, 25, 1, "intraday", ("intraday", "1D"), "15-minute candles"),
    Range("1W", "5 days", 30, 13, 5, "short", ("4D", "1W"), "30-minute candles"),
    Range("2W", "2 weeks", 60, 7, 10, "short", ("short", "2W"), "hourly candles"),
    Range("1M", "1 month", 60, 7, 21, "swing", ("swing", "1M"), "hourly candles"),
    Range("3M", "3 months", 180, 2, 63, "swing", ("3M",), "half-day candles"),
    Range(LONG, "6 months", 0, 1, 10, "positional", ("positional", "6M", "9M", "1Y", "5Y"), "daily candles"),
)}
MOODS = {"long": LONG, "intraday": "1D"}
OF = {p: r.key for r in RANGES.values() for p in r.periods}
assert set(OF) == set(EVERY) and all(r.style in FAMILY for r in RANGES.values())


def of(period: str | None) -> str:
    """The range that speaks for a holding time."""
    return OF.get(period or "", LONG)

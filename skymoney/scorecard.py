"""The scorecard: what the app promised, and what really happened.

Every full analysis of a size section writes down the plans of its strongest BUYs: the
chance of reaching the target, the chance of the stop and the average result. Each is then
followed on real prices to its end, whether or not anyone bought it, so the record cannot
be tidied up afterwards. When the losses go beyond what 19 years of tests showed, the app
says to pause. It only keeps score and gives advice. It places no orders and stops none.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime

import numpy as np
import pandas as pd

from . import clock, db
from .data import prices, universe

log = logging.getLogger("skymoney")
GROUPS = ("large", "mid", "small")  # the sections with 19 years of tests behind them
PLACES = 10  # shares the tested account held at once, a tenth of the money in each
# In the tests the account was more than 20% below its best on 6 to 9 days in 100, and more
# than 30% below on 1 in 100 (diary, test 8).
CAREFUL, PAUSE = 20.0, 30.0
ENOUGH = 30  # finished promises before their average means anything
TOGETHER = 1.7  # shares rise and fall together, so an average is this much less certain than its count suggests
GONE = 10  # sessions without a trade before a share counts as stopped
ENDS = {"target": "Target", "stop": "Stop loss", "time": "Time over", "gone": "Stopped trading"}
board: dict = {"state": "early", "why": "", "at": 0.0}
_lock = threading.Lock()


def record(segment: str, rows: list[dict], panel: prices.Panel, cost: float) -> int:
    """Write down the strongest BUYs of an analysis. A share is promised once at a time."""
    if segment not in GROUPS:
        return 0
    last, now = panel.close.index[-1], time.time()
    running = {r["symbol"] for r in db.rows("SELECT symbol FROM promises WHERE status='open'")}
    new = []
    for r in rows:
        p = r["usual"] and r["exact"] or r["plan"]
        if r.get("top") and p and r["symbol"] not in running:
            new.append((segment, r["symbol"], r["name"], now, last.date().isoformat(), float(panel.close[r["symbol"]].iloc[-1]), r["price"], p["stop"], p["target"], p["max_days"],
                        p["p_target"], p["p_stop"], p["ev_pct"], cost, float(panel.index.iloc[-1])))
    with db.tx() as c:
        c.executemany("INSERT INTO promises(segment,symbol,name,at,day,base,price,stop,target,days,p_target,p_stop,ev,cost,nifty) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", new)
    return len(new)


def follow(x: dict, f: pd.DataFrame, index: pd.Series) -> dict:
    """Play one promise forward on real days. A day that touched both levels counts as the
    stop, as in every test. Results are in %, after costs."""
    start, born = pd.Timestamp(x["day"]), datetime.fromtimestamp(x["at"], clock.IST).date()
    then = f["close"][f.index <= start]
    if not len(then):
        return x
    factor = x["base"] / float(then.iloc[-1])  # a split or bonus since then rescales the whole history
    factor = factor if abs(factor - 1) > 0.03 else 1.0
    price, stop, target = (x[k] / factor for k in ("price", "stop", "target"))
    path, out = {}, {"status": "open", "ended": None, "result": None}
    pct = lambda v: round(100 * (v / price - 1 - x["cost"]), 2)  # noqa: E731
    for n, (day, first, high, low, close) in enumerate(f.loc[f.index > start, ["open", "high", "low", "close"]].itertuples(), 1):
        if day.date() <= born:  # the hours before the promise do not count
            first = high = low = close
        way, at = ("stop", min(stop, first)) if low <= stop else ("target", max(target, first)) if high >= target else ("time", close) if n >= x["days"] else ("", close)
        path[day.date().isoformat()] = pct(at)
        if way:
            out = {"status": way, "ended": day.date().isoformat(), "result": pct(at)}
            break
    if out["status"] == "open" and (index.index > f.index[-1]).sum() > GONE:
        out = {"status": "gone", "ended": f.index[-1].date().isoformat(), "result": pct(float(f["close"].iloc[-1]))}
    level = index[index.index <= pd.Timestamp(out["ended"] or index.index[-1])]
    return x | out | {"path": path, "nifty_result": round(100 * (float(level.iloc[-1]) / x["nifty"] - 1), 2) if len(level) else None}


def update() -> None:
    """Move every running promise forward to the newest finished day."""
    running = db.rows("SELECT * FROM promises WHERE status='open'")
    if running:
        p = prices.load_panel(sorted({x["symbol"] for x in running}))
        done = [follow(x, p.frame(x["symbol"]), p.index) for x in running if x["symbol"] in p.close.columns and p.close[x["symbol"]].notna().any()]
        with db.tx() as c:
            c.executemany("UPDATE promises SET status=?, ended=?, result=?, nifty_result=?, path=? WHERE id=?",
                          [(x["status"], x["ended"], x["result"], x["nifty_result"], json.dumps(x["path"]), x["id"]) for x in done if isinstance(x.get("path"), dict)])


def book(rows: list[dict]) -> list[list]:
    """[day, value] of an account that starts at 100 and puts a tenth in each promise, in
    order, while it has a place free. This is how the tests bought."""
    taken: list[dict] = []
    for x in sorted(rows, key=lambda x: (x["at"], x["id"])):
        if sum(1 for y in taken if not y["ended"] or y["ended"] > x["day"]) < PLACES:
            taken.append(x)
    value, stake, last, out = 100.0, {}, {}, []
    for d in sorted({d for x in taken for d in x["path"]}):
        for x in taken:
            if d in x["path"]:
                stake.setdefault(x["id"], value / PLACES)
                last[x["id"]] = stake[x["id"]] * x["path"][d] / 100
        value = 100 + sum(last.values())
        out.append([d, round(value, 2)])
    return out


def below_best(values: list[float]) -> tuple[float, float]:
    """(how far below its best the account is now, and the furthest it ever was), in %."""
    if not values:
        return 0.0, 0.0
    v = np.array(values, dtype=float)
    falls = 100 * (1 - v / np.maximum.accumulate(v))
    return round(float(falls[-1]), 1), round(float(falls.max()), 1)


def _load() -> list[dict]:
    return [x | {"path": json.loads(x["path"] or "{}")} for x in db.rows("SELECT * FROM promises ORDER BY at, id")]


def judge(rows: list[dict]) -> dict:
    """Promised against real, for one section or for all of them."""
    mean = lambda xs: round(float(np.mean(xs)), 2) if xs else None  # noqa: E731
    done, running = [x for x in rows if x["ended"]], [x for x in rows if not x["ended"] and x["path"]]
    real, value = [x["result"] for x in done], book(rows)
    now, worst = below_best([100.0, *(v for _, v in value)])
    out = {"made": len(rows), "running": sum(1 for x in rows if not x["ended"]), "done": len(done), "promised": mean([x["ev"] for x in done]), "real": mean(real), "nifty": mean([x["nifty_result"] for x in done if x["nifty_result"] is not None]),
           "p_target": mean([100 * x["p_target"] for x in done]), "hit": mean([100.0 * (x["status"] == "target") for x in done]),
           "p_stop": mean([100 * x["p_stop"] for x in done]), "stopped": mean([100.0 * (x["status"] == "stop") for x in done]),
           "so_far": mean([list(x["path"].values())[-1] for x in running]), "nifty_far": mean([x["nifty_result"] for x in running if x["nifty_result"] is not None]), "fall": now, "worst": worst, "give": None, "short": False}
    if len(done) >= ENOUGH:
        out["give"] = round(2 * TOGETHER * float(np.std(real, ddof=1)) / math.sqrt(len(done)), 2)  # a gap this wide can still be luck
        out["short"] = out["promised"] - out["real"] > out["give"]
    return out


def verdict(groups: dict[str, dict], whole: dict, account: float, before: str = "early") -> tuple[str, str]:
    """(state, why): pause, careful, good, or too early to say. A pause for a deep fall
    lasts until most of the fall has been made up."""
    falls = [(f"The account behind the {universe.SEGMENTS[k].lower()} promises", g["fall"]) for k, g in groups.items()] + [("Your TEST account", account)]
    name, deepest = max(falls, key=lambda x: x[1])
    if deepest >= PAUSE or before == "pause" and deepest >= CAREFUL:
        return "pause", f"{name} is {deepest:.0f}% below its best. In 19 years of tests it was {PAUSE:.0f}% below on only about 1 day in 100, so something may have changed. Buy nothing new until it is back within {CAREFUL:.0f}%, and keep your stops where they are"
    for label, g in [("all sections together", whole), *((f"{universe.SEGMENTS[k].lower()}s", g) for k, g in groups.items())]:
        if g["short"]:
            return "pause", f"In {label}, {g['done']} finished promises made {g['real']:+.1f}% on average, and {g['promised']:+.1f}% was promised. That gap is too wide for bad luck. Buy nothing new until the engine has been checked"
    if deepest >= CAREFUL:
        return "careful", f"{name} is {deepest:.0f}% below its best. In the tests that happened every four or five years. Trade smaller, and do not add to losing positions"
    if whole["done"] < ENOUGH:
        return "early", f"{whole['done']} of the {ENOUGH} finished promises needed for a first verdict. Until then, treat every promise as unproven"
    return "good", f"{whole['done']} finished promises made {whole['real']:+.1f}% on average, and {whole['promised']:+.1f}% was promised. That is within normal luck"


def _account() -> float:
    return below_best([r["value"] for r in db.rows("SELECT value FROM equity ORDER BY day")])[0]


def view() -> dict:
    """Everything the page shows."""
    rows = _load()
    groups = {k: judge([x for x in rows if x["segment"] == k]) for k in GROUPS}
    whole, account = judge(rows), _account()
    curves = {k: dict(book([x for x in rows if x["segment"] == k])) for k in GROUPS}
    days, last, curve = sorted({d for c in curves.values() for d in c}), {k: 100.0 for k in GROUPS}, []
    for d in days:
        last.update({k: c[d] for k, c in curves.items() if d in c})
        curve.append([d, *(round(1000 * v) for v in last.values())])  # each account starts with a pretend Rs 1 lakh
    state, why = verdict(groups, whole, account, db.cache_get("score_state", math.inf) or "early")
    recent = [{k: x[k] for k in ("segment", "symbol", "name", "at", "price", "stop", "target", "days", "ev", "p_target", "p_stop", "status", "ended", "result", "nifty_result")} |
              {"now": list(x["path"].values())[-1] if x["path"] else None, "passed": len(x["path"]), "end": ENDS.get(x["status"], "")} for x in reversed(rows)]
    return {"state": state, "why": why, "groups": groups, "all": whole, "account": account, "curve": curve, "rows": recent[:200], "enough": ENOUGH, "careful": CAREFUL, "pause": PAUSE, "at": board["at"]}


def daily() -> list[str]:
    """After each close: follow the prices, judge again, and say so when the advice becomes stricter."""
    with _lock:
        update()
        now, rank = view(), {"good": 0, "early": 0, "careful": 1, "pause": 2}
        before = db.cache_get("score_state", math.inf) or "early"
        board.update(state=now["state"], why=now["why"], at=time.time())
        db.cache_put("score_state", now["state"])
        return [f"Scorecard: {now['why']}"] if rank[now["state"]] > rank.get(before, 0) else []


def loop(stop: threading.Event, tell) -> None:
    """A thread of its own, so that slow downloads never hold up the guarding of real orders."""
    seen, wait = None, 0.0
    while not stop.wait(5):
        if seen == clock.last_close_time() or time.time() < wait:
            continue
        close = clock.last_close_time()
        try:
            for text in daily():
                tell(text, "bad")
            seen = close
        except Exception as exc:
            log.warning("Scorecard: %s", type(exc).__name__)
            wait = time.time() + 600


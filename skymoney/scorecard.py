"""The scorecard: what the app promised, and what really happened.

Every full analysis of a size section writes down the plans of its strongest BUYs: the
chance of reaching the target, the chance of the stop and the average result. Each is then
followed on real prices to its end, whether or not anyone bought it, so the record cannot
be tidied up afterwards. When the losses go beyond what 19 years of tests showed, the app
says to pause. It only keeps score and gives advice. It places no orders and stops none.

Losers finish early, because a stop is hit sooner than a target. So a promise is judged only
once its whole planned time is over, even if it ended before that. What the market did better
or worse than usual is taken off first: a bad year for NIFTY is not a broken promise.

Each mood of the engine has a scorecard of its own. A same-day promise is followed on
15-minute candles: bought at the first one after it was made, and sold by 3:15 pm.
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

from . import clock, config, db, holding
from .analysis import plan, ranges
from .data import bars, prices, universe

log = logging.getLogger("skymoney")
GROUPS = ("large", "mid", "small")  # the sections with 19 years of tests behind them
MORE = {"small_more": "Small caps beyond the first 250", "etf": "ETFs", "penny": "Penny stocks", "new": "New arrivals", "short": "Short sales, same day"}  # followed too, but apart: no long test stands behind them
PLACES = 10  # shares the tested account held at once, a tenth of the money in each
# In the tests the account was more than 20% below its best on 6 to 9 days in 100, and more
# than 30% below on 1 in 100 (diary, test 8).
CAREFUL, PAUSE = 20.0, 30.0
ENOUGH = 30  # finished promises before their average means anything
DAY_CAREFUL, DAY_PAUSE = 10.0, 15.0  # for same-day trades. Chosen, not measured: no long test stands behind them
ALIKE = 0.1  # how much two promises over the same days share, once the market's own move is taken off
LAST_ENTRY = 14 * 60 + 30  # a same-day promise is not begun after 2:30 pm
GONE = 10  # sessions without a trade before a share counts as stopped
ENDS = {"target": "Target", "stop": "Stop loss", "time": "Time over", "gone": "Stopped trading", "missed": "Never bought: it opened beyond its stop or target"}
board: dict = {"state": "early", "why": "", "at": 0.0}
_lock = threading.Lock()


def record(segment: str, rows: list[dict], panel: prices.Panel, cost: float, view: str = ranges.LONG) -> int:
    """Write down the strongest BUYs of an analysis. A share is promised once at a time."""
    if segment not in GROUPS and segment not in MORE:
        return 0
    last, now = panel.close.index[-1], time.time()
    running = {r["symbol"] for r in db.rows("SELECT symbol FROM promises WHERE status='open' AND view=? AND (segment='short')=?", (view, segment == "short"))}
    new = []
    for r in rows:
        p = r["plan"] if view != ranges.LONG else r["usual"] and r["exact"] or r["plan"]
        if r.get("top") and p and r["symbol"] not in running:
            new.append((segment, r["symbol"], r["name"], now, last.date().isoformat(), float(panel.close[r["symbol"]].iloc[-1]), r["price"], p["stop"], p["target"], p["max_days"],
                        p["p_target"], p["p_stop"], p["ev_pct"], cost, float(panel.index.iloc[-1]), view))
    with db.tx() as c:
        c.executemany("INSERT INTO promises(segment,symbol,name,at,day,base,price,stop,target,days,p_target,p_stop,ev,cost,nifty,view) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", new)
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


def follow_day(x: dict, f: pd.DataFrame, nifty: pd.DataFrame) -> dict:
    """Play one same-day promise forward on 15-minute candles, in the same way."""
    born, minute = pd.Timestamp(datetime.fromtimestamp(x["at"], clock.IST).replace(tzinfo=None)), lambda g: g.index.hour * 60 + g.index.minute
    then, after = f["close"][f.index.normalize() <= pd.Timestamp(x["day"])], f[(f.index >= born) & (minute(f) <= LAST_ENTRY)]
    calendar = nifty.index[nifty.index >= born].normalize().unique()
    lost = {"status": "missed", "result": None, "nifty_result": None, "path": {}}
    if not len(then) or not len(after):  # too old for the candles there are, or it does not trade
        return x | lost | {"ended": calendar[-1].date().isoformat()} if len(calendar) > GONE else x
    day = after.index[0].normalize()
    if nifty.index[-1] < day + pd.Timedelta(hours=15):  # the day is not over
        return x
    factor = x["base"] / float(then.iloc[-1])
    factor = factor if abs(factor - 1) > 0.03 else 1.0
    stop, target, entry = x["stop"] / factor, x["target"] / factor, float(after["open"].iloc[0])
    ended, way_ = day.date().isoformat(), -1 if x.get("segment") == "short" else 1  # a short sale: sold first, bought back later
    if not way_ * stop < way_ * entry < way_ * target:
        return x | lost | {"ended": ended}
    today = f[(f.index >= after.index[0]) & (f.index < day + pd.Timedelta(hours=15, minutes=15))]
    way, at, when = "time", float(today["close"].iloc[-1]), today.index[-1]
    for t, first, high, low in today[["open", "high", "low"]].itertuples():
        hurt, won = (high >= stop, low <= target) if way_ < 0 else (low <= stop, high >= target)
        if hurt or won:
            way, at, when = ("stop", way_ * min(way_ * stop, way_ * first), t) if hurt else ("target", way_ * max(way_ * target, way_ * first), t)
            break
    result = round(100 * (way_ * (at / entry - 1) - x["cost"]), 2)
    n = nifty[(nifty.index >= after.index[0]) & (nifty.index <= when)]
    return x | {"status": way, "ended": ended, "result": result, "path": {ended: result}, "nifty_result": round(100 * (float(n["close"].iloc[-1]) / float(n["open"].iloc[0]) - 1), 2) if len(n) else None}


def update() -> None:
    """Move every running promise forward to the newest finished day."""
    running, done = db.rows("SELECT * FROM promises WHERE status='open'"), []
    long, day = [x for x in running if x["view"] == ranges.LONG], [x for x in running if x["view"] != ranges.LONG]
    if long:
        p = prices.load_panel(sorted({x["symbol"] for x in long}))
        done += [follow(x, p.frame(x["symbol"]), p.index) for x in long if x["symbol"] in p.close.columns and p.close[x["symbol"]].notna().any()]
    if day:
        frames = bars.load([prices.INDEX, *sorted({x["symbol"] for x in day})], 15)
        if prices.INDEX in frames:
            done += [follow_day(x, frames[x["symbol"]], frames[prices.INDEX]) for x in day if x["symbol"] in frames]
    if done:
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


def _load(view: str = ranges.LONG) -> list[dict]:
    """`full` marks promises whose whole planned time is over, however early they ended."""
    rows, gone = db.rows("SELECT * FROM promises WHERE view=? ORDER BY at, id", (view,)), {}
    for x in rows:
        day = datetime.fromtimestamp(x["at"], clock.IST).date()
        if day not in gone:
            gone[day] = holding.sessions_since(x["at"])
        x["path"], x["full"] = json.loads(x["path"] or "{}"), gone[day] >= x["days"]
    return rows


def _surprise(x: dict) -> float:
    """How much better than usual NIFTY did while the promise ran, in %."""
    if x["nifty_result"] is None:
        return 0.0
    return x["nifty_result"] - (100 * math.expm1(plan.MARKET * len(x["path"])) if x.get("view", ranges.LONG) == ranges.LONG else 0.0)


def _company(rows: list[dict]) -> float:
    """How many promises ran at the same time as one of them, on average."""
    start, long = np.array([x["at"] / 86400 for x in rows]), np.array([max(1.0, 1.45 * x["days"]) for x in rows])
    return float(np.mean([np.clip(1 - np.abs(start - a) / n, 0, 1).sum() for a, n in zip(start, long)]))


def judge(rows: list[dict]) -> dict:
    """Promised against real, for one section or for all of them."""
    mean = lambda xs: round(float(np.mean(xs)), 2) if xs else None  # noqa: E731
    rows = [x for x in rows if x["status"] != "missed"]
    ended = [x for x in rows if x["ended"]]
    done, running = [x for x in ended if x["full"]], [x for x in rows if x["path"] and not (x["ended"] and x["full"])]
    real, value = [x["result"] for x in done], book(rows)
    now, worst = below_best([100.0, *(v for _, v in value)])
    out = {"made": len(rows), "running": sum(1 for x in rows if not x["ended"]), "done": len(ended), "judged": len(done), "promised": mean([x["ev"] for x in done]), "real": mean(real), "nifty": mean([x["nifty_result"] for x in done if x["nifty_result"] is not None]),
           "p_target": mean([100 * x["p_target"] for x in done]), "hit": mean([100.0 * (x["status"] == "target") for x in done]),
           "p_stop": mean([100 * x["p_stop"] for x in done]), "stopped": mean([100.0 * (x["status"] == "stop") for x in done]),
           "so_far": mean([list(x["path"].values())[-1] for x in running]), "nifty_far": mean([x["nifty_result"] for x in running if x["nifty_result"] is not None]), "fall": now, "worst": worst, "give": None, "short": False, "luck": None}
    if len(done) >= ENOUGH:
        gap = np.array([x["ev"] - (x["result"] - _surprise(x)) for x in done])
        # Promises over the same days rise and fall together, so many of them are worth only a few.
        few = len(done) / (1 + max(0.0, _company(done) - 1) * ALIKE)
        out["give"] = round(2 * float(gap.std(ddof=1)) / math.sqrt(few), 2)  # a gap this wide can still be luck
        out["short"] = float(gap.mean()) > out["give"]
        out["luck"] = round(float(np.mean([_surprise(x) for x in done])), 2)
    return out


def verdict(groups: dict[str, dict], whole: dict, account: float, before: str = "early", view: str = ranges.LONG) -> tuple[str, str]:
    """(state, why): pause, careful, good, or too early to say. A pause for a deep fall
    lasts until most of the fall has been made up."""
    long, (careful, pause) = view == ranges.LONG, limits(view)
    falls = [(f"The account behind the {universe.SEGMENTS[k].lower()} promises", g["fall"]) for k, g in groups.items()] + [("Your TEST account", account)]
    name, deepest = max(falls, key=lambda x: x[1])
    if deepest >= pause or before == "pause" and deepest >= careful:
        why = f"In 19 years of tests it was {pause:.0f}% below on only about 1 day in 100, so something may have changed" if long else "Trading every day pays costs every day, and that adds up fast"
        return "pause", f"{name} is {deepest:.0f}% below its best. {why}. Buy nothing new until it is back within {careful:.0f}%, and keep your stops where they are"
    for label, g in [("all sections together", whole), *((f"{universe.SEGMENTS[k].lower()}s", g) for k, g in groups.items())]:
        if g["short"]:
            return "pause", f"In {label}, {g['judged']} promises whose time is over made {g['real']:+.1f}% on average, and {g['promised']:+.1f}% was promised. Even after allowing for the market, that gap is too wide for bad luck. Buy nothing new until the engine has been checked"
    if deepest >= careful:
        return "careful", f"{name} is {deepest:.0f}% below its best. {'In the tests that happened every four or five years. ' if long else ''}Trade smaller, and do not add to losing positions"
    if whole["judged"] < ENOUGH:
        return "early", f"{whole['judged']} of the {ENOUGH} promises needed for a first verdict have had their whole time. Until then, treat every promise as unproven"
    return "good", f"{whole['judged']} promises whose time is over made {whole['real']:+.1f}% on average, and {whole['promised']:+.1f}% was promised. That is within normal luck"


def limits(view: str) -> tuple[float, float]:
    return (CAREFUL, PAUSE) if view == ranges.LONG else (DAY_CAREFUL, DAY_PAUSE)


def _key(view: str) -> str:
    return "score_state" if view == ranges.LONG else f"score_state:{view}"


def _account() -> float:
    return below_best([r["value"] for r in db.rows("SELECT value FROM equity ORDER BY day")])[0]


def view(mood: str = "") -> dict:
    """Everything the page shows, for one range or for the mood the engine is in."""
    mood = mood or ranges.MOODS[config.get("mood")]
    every, (careful, pause) = _load(mood), limits(mood)
    rows, more = [x for x in every if x["segment"] in GROUPS], [x for x in every if x["segment"] in MORE]
    groups = {k: judge([x for x in rows if x["segment"] == k]) for k in GROUPS}
    whole, account = judge(rows), _account()
    curves = {k: dict(book([x for x in rows if x["segment"] == k])) for k in GROUPS}
    days, last, curve = sorted({d for c in curves.values() for d in c}), {k: 100.0 for k in GROUPS}, []
    for d in days:
        last.update({k: c[d] for k, c in curves.items() if d in c})
        curve.append([d, *(round(1000 * v) for v in last.values())])  # each account starts with a pretend Rs 1 lakh
    state, why = verdict(groups, whole, account, db.cache_get(_key(mood), math.inf) or "early", mood)
    recent = [{k: x[k] for k in ("segment", "symbol", "name", "at", "price", "stop", "target", "days", "ev", "p_target", "p_stop", "status", "ended", "result", "nifty_result")} |
              {"now": list(x["path"].values())[-1] if x["path"] else None, "passed": len(x["path"]), "full": x["full"], "end": ENDS.get(x["status"], "")} for x in reversed(every)]
    return {"state": state, "why": why, "groups": groups, "more": [{"key": k, "label": label, **judge([x for x in more if x["segment"] == k])} for k, label in MORE.items() if any(x["segment"] == k for x in more)], "all": whole, "account": account, "curve": curve, "rows": recent[:200], "enough": ENOUGH, "careful": careful, "pause": pause, "at": board["at"], "view": mood}


def daily() -> list[str]:
    """After each close: follow the prices, judge again, and say so when the advice becomes stricter."""
    with _lock:
        update()
        now, rank = view(), {"good": 0, "early": 0, "careful": 1, "pause": 2}
        key = _key(now["view"])
        before = db.cache_get(key, math.inf) or "early"
        board.update(state=now["state"], why=now["why"], at=time.time())
        db.cache_put(key, now["state"])
        return [f"Scorecard: {now['why']}"] if rank[now["state"]] > rank.get(before, 0) else []


def switched() -> None:
    """The mood changed: show the advice of the other scorecard."""
    now = view()
    board.update(state=now["state"], why=now["why"])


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


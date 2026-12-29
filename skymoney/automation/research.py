"""The night's research: whole sections, analysed exactly as the Analyse button does it.

What qualifies is decided here by plain rules. The AI is asked about the few that did,
and only to comment: if it fails, the trade says so and nothing else changes.

It works in the mood of the engine. In the Intraday mood the votes come from 15-minute
candles, and each trade is bought in the morning and sold by 3:15 pm the same day.
"""

from __future__ import annotations

import logging
import time
from datetime import date

from .. import __version__, brain, clock, config, db, scanner, scorecard
from ..analysis import ensemble, plan, ranges
from ..data import news, universe
from ..money import rupees
from . import market_days, proposals

log = logging.getLogger("skymoney")
SECTIONS = ("large", "mid", "small", "etf", "penny", "new", "bond", "mf")  # in this order. A share found in two is judged in the first
INCOME = ("bond", "mf")  # judged on yield or past returns, not by the strategies. Only in the Longterm mood
SPARE = 5  # qualifying shares looked at beyond the number of new trades allowed
PART = 250  # companies judged together, at most
COMPANY = 30  # and at least this many, because votes compare shares with each other
YOUNG = 120  # sessions of history below which most strategies cannot say anything
STOP_AT = "09:00"  # the night run begins no new part after this, so that you can still answer before 9:15
PREMIUM = 1.0  # %, how far an ETF may trade from the value of what it holds
# Seconds for each share, measured on the owner's computer on 29 December 2026, until a night run has measured its own
PACE = {"large": 0.35, "mid": 0.35, "small": 0.35, "etf": 0.15, "penny": 0.35, "new": 0.35, "bond": 0.05, "mf": 0.05}


class NotReady(RuntimeError):
    """The day's prices are not published yet. Trying again later will do."""


def screen(r: dict, segment: str = "") -> list[str]:
    """Why something does not qualify, or [] if it does. A high buy vote alone is not enough.
    Each kind has checks of its own: an ETF, a bond or a fund has no company accounts."""
    if r["action"] != "BUY":
        lock = r.get("lock") or {}
        if r["action"] == "WATCH" and lock.get("why") and r["buy"] >= config.get("min_buy_pct"):
            return ["Locked at a daily price limit, now or in the last few days"]
        if r["action"] == "WATCH" and r.get("same_day") is False and is_day(r) and r["buy"] >= config.get("min_buy_pct"):
            return ["May not be bought and sold on the same day"]
        return ["No BUY signal"]
    if r["kind"] == "bond":
        return [text for text, bad in (("Bond that hardly trades", r["turnover"] < 1e6), ("Bond whose terms could not be read", not r["bond"].get("ytm") and r["bond"].get("type") != "gold")) if bad]
    if r["kind"] == "mf":
        return ["Fund with less than 3 years of history"] if r["fund"]["years"] < 3 else []
    out, p = [], plan_of(r)
    if r["bars"] < YOUNG:
        out.append(f"Less than {YOUNG} days of trading history, too little for most strategies")
    if r["kind"] == "etf":
        if r["premium"] is None:
            out.append("ETF: the value of what it holds is not known")
        elif abs(r["premium"]) > PREMIUM:
            out.append(f"ETF: trades more than {PREMIUM:g}% away from the value of what it holds")
    elif r["health"] in ("Weak", "Unknown") or r["health_score"] is None:
        out.append("Company accounts are weak or missing")
    elif r["health_score"] < config.get("auto_min_health"):
        out.append(f"Business score below your {config.get('auto_min_health'):g}")
    if r["turnover"] < config.get("auto_min_turnover") * 1e7:
        out.append("Too little trading")
    if not p or p["ev_pct"] <= 0 and not is_day(r):  # same-day trades hardly ever do. They say so, and stay in TEST
        out.append("No plan that pays after costs")
    return out


def screen_short(r: dict) -> list[str]:
    """The same for a short sale. The scanner already leaves out shares that are locked, held,
    thinly traded or not allowed on the same day."""
    if r["action"] != "SELL" or not r.get("short") or not is_day(r):
        return ["No short sale"]
    out = []
    if proposals.test_only(r["symbol"], r["price"], r["kind"]):
        out.append("Penny stock or new arrival: never sold short")
    if r["turnover"] < config.get("auto_min_turnover") * 1e7:
        out.append("Too little trading")
    return out


def is_day(r: dict) -> bool:
    return r.get("view", ranges.LONG) != ranges.LONG


def plan_of(r: dict) -> dict | None:
    """The plan the engine itself stands behind: the section's usual hold, as in the tests,
    or in the Intraday mood the one that is out by 3:15 pm."""
    if is_day(r):
        return r["plan"] if r["plan"] and r["plan"]["style"] == "intraday" else None
    return r["usual"] and r["exact"] or r["plan"]


def entry_range(p: dict, price: float, atr: float) -> tuple[float, float]:
    """The prices at which the plan still makes sense the next morning. Half a usual day's
    move either way, less upwards when the reward would no longer be worth the risk. A same-day target is so near
    that even a little more matters."""
    least = plan.EVERY[p["style"]].min_rr
    worth = (p["target"] + least * p["stop"]) / (1 + least)
    high = price + min(0.5 * atr, max((0.05 if p["style"] == "intraday" else 0.15) * atr, worth - price))
    low = max(price - 0.5 * atr, (price + p["stop"]) / 2)
    return plan.tick(low, down=False), plan.tick(high)


def short_range(p: dict, price: float, atr: float) -> tuple[float, float]:
    """The same for a short sale, turned around: too low is where the reward ends."""
    least = plan.STYLES["intraday"].min_rr
    worth = (p["target"] + least * p["stop"]) / (1 + least)
    low = price - min(0.5 * atr, max(0.05 * atr, price - worth))
    high = min(price + 0.5 * atr, (price + p["stop"]) / 2)
    return plan.tick(low, down=False), plan.tick(high)


def _votes(s: scanner.Scan, symbol: str) -> dict:
    votes = [v for v in ensemble.votes(s.signals, symbol) if v["score"] is not None and v["weight"] >= 0.2 and abs(v["score"]) > 0.3]
    return {"votes_for": [v["label"] for v in sorted(votes, key=lambda v: -v["score"]) if v["score"] > 0][:6], "votes_against": [v["label"] for v in sorted(votes, key=lambda v: v["score"]) if v["score"] < 0][:6]}


def snapshot(r: dict, s: scanner.Scan, rank: int = 1, among: int = 0) -> dict:
    """Everything needed to judge the trade later, as it was tonight."""
    base = {"symbol": r["symbol"], "side": "BUY", "name": r["name"], "sector": r["sector"], "segment": s.segment, "kind": r["kind"], "price": r["price"], "buy": r["buy"], "sell": r["sell"], "strength": r.get("strength", r["buy"]), "rank": rank,
            "turnover": r["turnover"], "engine": __version__}
    what = {"etf": "ETFs", "bond": "bonds", "mf": "funds"}.get(s.segment, universe.SEGMENTS[s.segment].lower() + (" companies" if s.segment in universe.SIZE else ""))
    place = f"Number {rank} of the Buys that passed every check, among {among or len(s.rows)} {what}"
    if s.segment in INCOME:
        risks = ["Its score comes from past returns, and past winners often fade", "It is bought at the official price of the day, which nobody knows beforehand"] if s.segment == "mf" else ["Bonds trade little, so selling before the end can cost a lot", "Its price falls when interest rates rise"]
        return {**base, "stop": None, "target": None, "entry_low": None, "entry_high": None, "period": None, "ev_pct": None, "health": None, "news": None, "reasons": [place, f"Score {r['buy']} of 100", *r["notes"], f"Meant for: {r['style_why'][0].lower() + r['style_why'][1:]}"],
                "risks": [*risks, "There is no stop loss. How much you hold of it is your protection"], "day": universe.latest_bhav()["day"]}
    short = r["action"] == "SELL"
    p, day, view = r["short"] if short else plan_of(r), is_day(r), ranges.RANGES[s.view]
    atr = r["price"] * r["atr_pct"] / 100
    low, high = (short_range if short else entry_range)(p, r["price"], atr)
    risks = [f"It reaches its stop loss before its target in {100 * p['p_stop']:.0f}% of the simulated futures", *r["warnings"]]
    if short:
        risks = ["If it locks at its upper daily limit, nobody sells and you cannot buy it back. The exchange then settles it in an auction, which can cost far more than the stop loss", "A short sale can lose more than you put in", *risks]
    if day and p["ev_pct"] <= 0:
        risks.insert(0, f"After costs a trade like this is expected to lose {-p['ev_pct']:.2f}% on average. It is suggested for TEST money only")
    if only := proposals.test_only(r["symbol"], r["price"], r["kind"]):
        risks.insert(0, f"{only}: TEST money only, always. TEST results for such shares look better than real life, because many hit their daily limit and then nobody trades")
    if r["news"]["word"] == "Bad" and not any("headlines" in x for x in risks):
        risks.append("Recent headlines about it are mostly bad")
    size = f"for a trade of {rupees(scanner.TYPICAL_TRADE)}"
    reasons = [place.replace("Buys", "short sales") if short else place, f"{r['sell'] if short else r['buy']}% of the votes say {'sell' if short else 'buy'}", *([f"Business: {r['health'].lower()}, {r['health_score']} of 100"] if r["health_score"] is not None and not short else []),
               f"Average result {p['ev_pct']:+.1f}% after costs {size}, {'sold and bought back on the same day' if short else 'bought and sold on the same day' if day else 'over ' + p['label']}"]
    if not short:
        reasons.append(f"Shares with votes like these made money {r['hit']:.0f}% of the time over the next {view.next if day else '10 trading days'}, against {r['base']:.0f}% for the group")
    return {**({"product": "MIS"} if day else {}), **({"short": True} if short else {}), **base, **({"side": "SELL"} if short else {}), "atr": round(atr, 2), "entry_low": low, "entry_high": high,
            "stop": p["stop"], "target": p["target"], "rr": p["rr"], "gain_pct": p["gain_pct"], "risk_pct": p["risk_pct"], "period": p["style"], "period_label": p["label"], "days": p["max_days"],
            "p_target": p["p_target"], "p_stop": p["p_stop"], "ev_pct": p["ev_pct"], "health": r["health"], "health_score": r["health_score"], "test_only": bool(only),
            "pillars": s.health.get(r["symbol"], {}).get("pillars", {}), "news": r["news"]["word"], "headlines": [{k: n[k] for k in ("title", "source", "date")} for n in s.news.get(r["symbol"], [])[:4]],
            **_votes(s, r["symbol"]), "reasons": reasons, "risks": risks, "day": s.panel.close.index[-1].date().isoformat()}


def wake_ai() -> str:
    """Start the local AI if it is needed. Returns why it cannot be used, or ""."""
    if not config.get("ai_enabled") or not config.get("auto_ai"):
        return "off"
    if config.get("ai_provider") != "ollama":
        return ""
    try:
        return "" if brain.ollama()["running"] or brain.start_ollama()["running"] else "The AI did not start"
    except Exception as exc:
        return str(exc) if isinstance(exc, brain.BrainError) else "The AI did not start"


def comment(r: dict, s: scanner.Scan, problem: str) -> dict:
    """The AI's reading of the accounts and news. Text only, and marked when incomplete."""
    if problem:
        return {"status": "off"} if problem == "off" else {"status": "incomplete", "why": problem}
    try:
        a = scanner.opinion(r, s)
        return {"status": "done", **{k: a[k] for k in ("summary", "for", "against", "news_tone", "model")}}
    except scanner.Stopped:
        raise
    except Exception as exc:
        log.warning("Automation, AI: %s", type(exc).__name__)
        return {"status": "incomplete", "why": str(exc) if isinstance(exc, brain.BrainError) else "The AI gave no usable answer"}


# ---------- which sections, and how many of each ----------

def day_only() -> bool:
    return scanner.mood() != ranges.LONG


def open_to(segment: str) -> list[dict]:
    """What there is to analyse in a section, best first. In the Intraday mood that leaves out
    shares that may not be bought and sold on the same day."""
    found = universe.members(segment)
    return [i for i in found if i["series"] == "EQ"] if day_only() else found


def sections() -> list[dict]:
    """Every section with what you chose and what there is, for the screen."""
    pace, out = db.cache_get(f"auto_pace:{scanner.mood()}", 90 * 86400) or {}, []
    for seg in SECTIONS:
        if seg in INCOME and day_only():
            continue
        try:
            there, problem = len(open_to(seg)), ""
        except Exception as exc:
            there, problem = None, f"The list could not be read: {type(exc).__name__}"
        want = config.get(f"auto_n_{seg}")
        out.append({"key": seg, "label": universe.SEGMENTS[seg], "on": config.get(f"auto_{seg}"), "want": want, "there": there, "use": min(want or there, there) if there is not None else None, "pace": pace.get(seg, PACE[seg]), "problem": problem})
    return out


def _parts(segment: str) -> list[tuple[list[dict], set[str] | None]]:
    """(company, who of them is judged) for each part. None means the usual group, analysed
    just as the Analyse button does it, which also teaches the strategies."""
    found, usual = open_to(segment), scanner.WHOLE.get(segment, 0)
    n, out, at = config.get(f"auto_n_{segment}") or len(found), [], 0
    n = min(n, len(found))
    if usual:
        whole = universe.members(segment)
        first = [i["symbol"] for i in whole[:usual]]
        if n >= min(usual, len(found)):
            out, found = [([], None)], [i for i in found if i["symbol"] not in set(first)]
            n -= min(usual, n)
        else:
            return [(whole[:usual], {i["symbol"] for i in found[:n]})]
    while at < n:
        end = min(n, at + PART)
        near = max(0, min(at, len(found) - COMPANY))
        out.append((found[near:max(end, near + COMPANY)], {i["symbol"] for i in found[at:end]}))
        at = end
    return out


def _judge(segment: str, view: str, seen: set[str], newest: date, late, note) -> tuple[list[tuple[dict, scanner.Scan]], str, bool]:
    """Analyse one section part by part. Returns (rows with their scans, what went wrong, whether
    the usual group was analysed whole).
    A part that fails is left out, and what was done before it stays."""
    rows, problems, name = [], [], universe.SEGMENTS[segment]
    if segment in INCOME:
        s = scanner.build(segment, config.get(f"auto_n_{segment}") or 100_000, "", {})
        return [(r, s) for r in s.rows], "", False
    parts = _parts(segment)
    for n, (crowd, only) in enumerate(parts):
        if late():
            problems.append(f"{name}: stopped after {len(rows)}, because the market opens soon")
            break
        note(f"{name}, part {n + 1} of {len(parts)}" if len(parts) > 1 else name)
        try:
            if only is None:
                s = scanner.build(segment, scanner.WHOLE[segment], "", {}, view=view)
            elif not (only := only - seen):
                continue
            else:
                s = scanner.build_part(segment, crowd, only, view)
        except scanner.Stopped:
            raise
        except Exception as exc:
            log.warning("Automation, %s: %s", segment, type(exc).__name__, exc_info=True)
            problems.append(f"{name} could not be analysed{f' beyond the first {len(rows)}' if rows else ''}: {str(exc)[:200] or type(exc).__name__}")
            continue
        last = min((t.close.index[-1].date() for t in (s.panel, s.bars) if t is not None), default=newest)
        if last < newest:
            if rows:
                problems.append(f"{name}: some prices stop at {last:%d %B}")
                continue
            raise NotReady(f"Prices for {name.lower()} companies stop at {last:%d %B}")
        rows += [(r, s) for r in s.rows if r["symbol"] not in seen]
        seen |= {r["symbol"] for r, _ in rows}
    return rows, "; ".join(problems), any(only is None for _, only in parts)


def _keep_score(segment: str, rows: list, usual: bool, view: str) -> None:
    """The scorecard follows new and bigger sections too, each apart from the tested ones."""
    group = "small_more" if segment == "small" else segment
    if usual:
        first = {i["symbol"] for i in universe.members(segment)[:scanner.WHOLE[segment]]}
        rows = [(r, s) for r, s in rows if r["symbol"] not in first]
    if group not in scorecard.MORE:
        return
    best = sorted((x for x in rows if x[0]["action"] == "BUY"), key=lambda x: (-x[0]["buy"], -x[0]["strength"]))[:scanner.TOP]
    for n, (r, s) in enumerate(best, 1):
        try:
            scorecard.record(group, [{**r, "top": n}], s.panel, scanner.cost_of(r["kind"], "CNC" if view == ranges.LONG else "MIS"), view)
        except Exception as exc:
            log.warning("Scorecard, %s: %s", group, type(exc).__name__)


def _strongest(x: tuple) -> tuple:
    r = x[0]
    return (-max(r["buy"], r["sell"]), -abs(r.get("strength", r["buy"]) - 50))


def _mixed(picks: dict[str, list]) -> list:
    """Shares and ETFs by their votes. Bonds and funds are scored in another way, so votes
    cannot be compared with them: the best one of each comes after the two best shares."""
    market = sorted([x for seg, xs in picks.items() if seg not in INCOME for x in xs], key=_strongest)[:config.get("auto_max_new") + SPARE]
    extra = [picks[seg][0] for seg in INCOME if picks.get(seg)]
    return [*market[:2], *extra, *market[2:]]


def study(session: str) -> dict:
    """Analyse the chosen sections for this trading day. Runs inside the app's one background job."""
    job, newest = scanner.job, market_days.session_before(date.fromisoformat(session))
    job.say("Checking that today's prices are out")
    have = date.fromisoformat(universe.latest_bhav()["day"])
    if have < newest:
        raise NotReady(f"NSE's prices for {newest:%d %B} are not published yet")
    view, end = scanner.mood(), market_days.at(date.fromisoformat(session), STOP_AT)
    begun_late = clock.now() >= end  # by hand during the day: then there is no hurry
    late = lambda: not begun_late and clock.now() >= end  # noqa: E731
    out = {"view": view, "session": session, "day": newest.isoformat(), "analysed": 0, "buys": 0, "qualified": 0, "sections": [], "parts": [], "turned_down": {}, "problems": [], "picks": []}
    picks: dict[str, list[tuple[dict, scanner.Scan]]] = {}
    shorts, seen, most, pace = [], set(), config.get("auto_top"), db.cache_get(f"auto_pace:{view}", 90 * 86400) or {}
    with_shorts = view == "1D" and config.get("auto_short")
    for seg in [x for x in SECTIONS if config.get(f"auto_{x}") and not (x in INCOME and view != ranges.LONG)]:
        name, began = universe.SEGMENTS[seg], time.monotonic()
        try:
            rows, problem, usual = _judge(seg, view, seen, newest, late, lambda text: job.say(f"Analysing {text}"))
        except (scanner.Stopped, NotReady):
            raise
        except Exception as exc:
            log.warning("Automation, %s: %s", seg, type(exc).__name__, exc_info=True)
            rows, problem, usual = [], f"{name} could not be analysed: {str(exc)[:200] or type(exc).__name__}", False
        if problem:
            out["problems"].append(problem)
        if not rows:
            continue
        good, removed = [], {}
        for r, s in rows:
            against = screen(r, seg)
            if with_shorts and r["action"] == "SELL" and not screen_short(r):
                shorts.append((r, s))
            if not against:
                good.append((r, s))
            elif against != ["No BUY signal"]:
                for text in against:
                    removed[text] = removed.get(text, 0) + 1
        good.sort(key=_strongest)  # checked first, picked after: a share that fails a check takes nobody's place
        if len(good) > most:
            removed[f"Passed every check, but not among the strongest {most} of its section"] = len(good) - most
        picks[seg] = good[:most]
        out["sections"].append(seg)
        out["analysed"] += len(rows)
        out["buys"] += (buys := sum(r["action"] == "BUY" for r, _ in rows))
        out["qualified"] += len(picks[seg])
        out["parts"].append({"key": seg, "label": name, "asked": config.get(f"auto_n_{seg}"), "analysed": len(rows), "buys": buys, "passed": len(good), "removed": removed})
        for text, n in removed.items():
            out["turned_down"][text] = out["turned_down"].get(text, 0) + n
        pace[seg] = round((time.monotonic() - began) / len(rows), 3)
        if seg not in INCOME:
            _keep_score(seg, rows, usual, view)
    if not out["sections"]:
        raise RuntimeError(out["problems"][0] if out["problems"] else "Choose at least one section for the automation to analyse")
    db.cache_put(f"auto_pace:{view}", pace)
    among = {x["key"]: x["analysed"] for x in out["parts"]}
    chosen = [(x, next(n for n, y in enumerate(picks[x[1].segment], 1) if y is x)) for x in _mixed(picks)]
    if with_shorts:
        shorts.sort(key=_strongest)
        out["shorts"] = len(shorts)
        chosen += [(x, n) for n, x in enumerate(shorts[:min(most, config.get("auto_max_new") + SPARE)], 1)]
        chosen.sort(key=lambda x: _strongest(x[0]))
    problem = wake_ai() if chosen else "off"
    for n, ((r, s), rank) in enumerate(chosen, 1):
        job.say(f"Asking the AI about {r['symbol']}, {n} of {len(chosen)}" if not problem else "Writing down the trades")
        ai = comment(r, s, problem) if s.segment not in INCOME else {"status": "off"}
        pick = snapshot(r, s, rank, among[s.segment])
        if ai["status"] == "incomplete":
            pick["risks"].append("The AI part of the research is incomplete, so nobody has read the news for you")
        out["picks"].append({**pick, "ai": ai})
    out["mood"] = {k: v for k, v in _mood().items() if k in ("word", "count")}
    return out


def _mood() -> dict:
    try:
        return news.market()
    except Exception:
        return {}

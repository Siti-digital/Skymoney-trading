"""The night's research: whole sections, analysed exactly as the Analyse button does it.

What qualifies is decided here by plain rules. The AI is asked about the few that did,
and only to comment: if it fails, the trade says so and nothing else changes.

It works in the mood of the engine. In the Intraday mood the votes come from 15-minute
candles, and each trade is bought in the morning and sold by 3:15 pm the same day.
"""

from __future__ import annotations

import logging
from datetime import date

from .. import __version__, brain, config, scanner
from ..analysis import ensemble, plan, ranges
from ..data import news, universe
from . import market_days

log = logging.getLogger("skymoney")
SECTIONS = ("large", "mid", "small")  # the ones with 19 years of tests behind them
SPARE = 5  # qualifying shares looked at beyond the number of new trades allowed


class NotReady(RuntimeError):
    """The day's prices are not published yet. Trying again later will do."""


def screen(r: dict) -> list[str]:
    """Why a share does not qualify, or [] if it does. A high buy vote alone is not enough."""
    if r["action"] != "BUY":
        return ["No BUY signal"]
    out, p = [], plan_of(r)
    if not r["top"]:
        out.append(f"Not one of its section's strongest {scanner.TOP}")
    if r["health"] in ("Weak", "Unknown") or r["health_score"] is None:
        out.append("Company accounts are weak or missing")
    elif r["health_score"] < config.get("auto_min_health"):
        out.append(f"Business score below your {config.get('auto_min_health'):g}")
    if r["turnover"] < config.get("auto_min_turnover") * 1e7:
        out.append("Too little trading")
    if not p or p["ev_pct"] <= 0 and not is_day(r):  # same-day trades hardly ever do. They say so, and stay in TEST
        out.append("No plan that pays after costs")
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


def snapshot(r: dict, s: scanner.Scan) -> dict:
    """Everything needed to judge the trade later, as it was tonight."""
    p, name = plan_of(r), universe.SEGMENTS[s.segment].lower()
    atr = r["price"] * r["atr_pct"] / 100
    low, high = entry_range(p, r["price"], atr)
    votes = [v for v in ensemble.votes(s.signals, r["symbol"]) if v["score"] is not None and v["weight"] >= 0.2 and abs(v["score"]) > 0.3]
    risks = [f"It reaches its stop loss before its target in {100 * p['p_stop']:.0f}% of the simulated futures", *r["warnings"]]
    day, view = is_day(r), ranges.RANGES[s.view]
    if day and p["ev_pct"] <= 0:
        risks.insert(0, f"After costs a trade like this is expected to lose {-p['ev_pct']:.2f}% on average. It is suggested for TEST money only")
    if r["news"]["word"] == "Bad" and not any("headlines" in x for x in risks):
        risks.append("Recent headlines about it are mostly bad")
    return {**({"product": "MIS"} if day else {}), "symbol": r["symbol"], "side": "BUY", "name": r["name"], "sector": r["sector"], "segment": s.segment, "price": r["price"], "atr": round(atr, 2), "entry_low": low, "entry_high": high,
            "stop": p["stop"], "target": p["target"], "rr": p["rr"], "gain_pct": p["gain_pct"], "risk_pct": p["risk_pct"], "period": p["style"], "period_label": p["label"], "days": p["max_days"],
            "p_target": p["p_target"], "p_stop": p["p_stop"], "ev_pct": p["ev_pct"], "buy": r["buy"], "sell": r["sell"], "strength": r["strength"], "rank": r["top"], "health": r["health"], "health_score": r["health_score"],
            "pillars": s.health.get(r["symbol"], {}).get("pillars", {}), "turnover": r["turnover"], "news": r["news"]["word"], "headlines": [{k: n[k] for k in ("title", "source", "date")} for n in s.news.get(r["symbol"], [])[:4]],
            "votes_for": [v["label"] for v in sorted(votes, key=lambda v: -v["score"]) if v["score"] > 0][:6], "votes_against": [v["label"] for v in sorted(votes, key=lambda v: v["score"]) if v["score"] < 0][:6],
            "reasons": [f"Number {r['top']} of the strongest Buys among {len(s.rows)} {name} companies", f"{r['buy']}% of the votes say buy", f"Business: {r['health'].lower()}, {r['health_score']} of 100",
                        f"Average result {p['ev_pct']:+.1f}% after costs, {'bought and sold on the same day' if day else 'over ' + p['label']}", f"Shares with votes like these made money {r['hit']:.0f}% of the time over the next {view.next if day else '10 trading days'}, against {r['base']:.0f}% for the group"],
            "risks": risks, "engine": __version__, "day": s.panel.close.index[-1].date().isoformat()}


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


def study(session: str) -> dict:
    """Analyse the chosen sections for this trading day. Runs inside the app's one background job."""
    job, newest = scanner.job, market_days.session_before(date.fromisoformat(session))
    job.say("Checking that today's prices are out")
    have = date.fromisoformat(universe.latest_bhav()["day"])
    if have < newest:
        raise NotReady(f"NSE's prices for {newest:%d %B} are not published yet")
    view = scanner.mood()
    out = {"view": view, "session": session, "day": newest.isoformat(), "analysed": 0, "buys": 0, "qualified": 0, "sections": [], "turned_down": {}, "problems": [], "picks": []}
    good: list[tuple[dict, scanner.Scan]] = []
    for seg in [x for x in SECTIONS if config.get(f"auto_{x}")]:
        name = universe.SEGMENTS[seg]
        try:
            s = scanner.build(seg, scanner.WHOLE[seg], "", {}, view=view)
        except scanner.Stopped:
            raise
        except Exception as exc:
            log.warning("Automation, %s: %s", seg, type(exc).__name__, exc_info=True)
            out["problems"].append(f"{name} could not be analysed: {str(exc)[:200] or type(exc).__name__}")
            continue
        last = min(t.close.index[-1].date() for t in (s.panel, s.bars) if t is not None)
        if last < newest:
            raise NotReady(f"Prices for {name.lower()} companies stop at {last:%d %B}")
        out["sections"].append(seg)
        out["analysed"] += len(s.rows)
        for r in s.rows:
            against = screen(r)
            out["buys"] += r["action"] == "BUY"
            if not against:
                good.append((r, s))
            elif r["action"] == "BUY":
                for text in against:
                    out["turned_down"][text] = out["turned_down"].get(text, 0) + 1
    if not out["sections"]:
        raise RuntimeError(out["problems"][0] if out["problems"] else "Choose at least one section for the automation to analyse")
    out["qualified"] = len(good)
    good.sort(key=lambda x: (-x[0]["buy"], -x[0]["strength"]))
    good = good[:config.get("auto_max_new") + SPARE]
    problem = wake_ai() if good else "off"
    for n, (r, s) in enumerate(good, 1):
        job.say(f"Asking the AI about {r['symbol']}, {n} of {len(good)}" if not problem else "Writing down the trades")
        ai = comment(r, s, problem)
        pick = snapshot(r, s)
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

"""The clockwork: what is due, and one place that says what is going on.

    evening          research for the next trading day, then trades to approve
    8:45 am          a reminder if something still needs you
    entry window     approved trades are checked and sent (execution.py)
    3:35 pm          what became of them

Each stage is written down in the database, so a restart neither repeats nor loses one.
Research that was missed because the computer was off runs as soon as it is on again,
up to the moment the market opens.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from .. import clock, config, desktop, reviews, scanner
from ..analysis import ranges
from ..broker import kite
from ..microstructure import recorder
from ..money import rupees
from . import accounts, execution, market_days, proposals, research, store

log = logging.getLogger("skymoney")
REMIND, REPORT, REPORT_END = "08:45", "15:35", "20:00"
TRIES = 3
NEWS_FROM = clock.time(10, 0)  # on a day without trading, when to remind you of the news
AGAIN, LATE_FILE = 600.0, 1200.0  # seconds until another try, after a fault and while NSE's file is not out
_lookup = lambda symbol: None  # noqa: E731
_push = lambda title, text: None  # noqa: E731
_recovered = False
_days = 0.0


def tell(title: str, text: str, tone: str = "info") -> None:
    """Into the bell, and to Windows."""
    store.ring(title, text, tone)
    try:
        _push(title, text)
    except Exception as exc:
        log.warning("Windows notification: %s", type(exc).__name__)


# ---------- research ----------

def session_for(at: datetime, by_hand: bool = False) -> str:
    """The trading day that research started now is for. By hand it may still be today."""
    today = at.date()
    if by_hand and market_days.is_session(today) and at < market_days.at(today, proposals.until()):
        return today.isoformat()
    return market_days.next_session(at).isoformat()


def research_due(at: datetime) -> str | None:
    """The trading day whose research should start now, if any."""
    day = market_days.next_session(at)
    session, done = day.isoformat(), None
    if at < market_days.at(market_days.session_before(day), config.get("auto_time")):
        return None
    done = store.run(session, "research")
    if not done or done["status"] == "running":  # left over from a run that was cut off
        return session
    if done["status"] == "done" and done["body"].get("view", ranges.LONG) != scanner.mood():  # you changed the mood since
        return session
    if done["status"] == "waiting" and time.time() - done["ended"] > LATE_FILE:
        return session
    return session if done["status"] == "failed" and done["tries"] < TRIES and time.time() - done["ended"] > AGAIN else None


def _work(session: str) -> None:
    """Research and trades, inside the app's one background job."""
    with desktop.awake():
        tries = store.begin(session, "research")
        try:
            found = research.study(session)
        except scanner.Stopped:
            store.end(session, "research", "stopped", "You stopped it")
            raise
        except research.NotReady as exc:
            first = (store.run(session, "research") or {}).get("note") != str(exc)
            store.end(session, "research", "waiting", str(exc))
            if first:
                tell("Research is waiting for prices", f"{exc}. Trying again every {LATE_FILE / 60:.0f} minutes")
            return
        except Exception as exc:
            text = str(exc)[:300] or type(exc).__name__
            store.end(session, "research", "failed", text)
            if tries >= TRIES:
                tell("Tonight's research failed", f"{text}. No trades were suggested. You can try again on the Automation page", "bad")
            raise
        store.end(session, "research", "done", "; ".join(found["problems"]), found)
        _suggest(session, found, proposals.modes())


def _suggest(session: str, found: dict, modes) -> None:
    """Trades for each account, then one message about all of them."""
    if found.get("view", ranges.LONG) != scanner.mood():  # you changed the mood while it was researching. It runs again
        return
    lines, count = [], 0
    for mode in modes:
        n, text = _for(session, mode, found["picks"])
        count += n
        lines.append(text)
    day, short = proposals.day_name(session), [r["symbol"] for r in found["picks"]]
    n = found.get("shorts") or 0
    more = f", and {n} short sale{'s' if n != 1 else ''}" if n else ""
    text = f"Looked at {found['analysed']:,}: {found['buys']} have a BUY signal and {found['qualified']} qualify{more}. {' '.join(lines)}"
    if found["problems"]:
        text += f" Problems: {'; '.join(found['problems'])}."
    if any(p["ai"]["status"] == "incomplete" for p in found["picks"]):
        text += " The AI part is incomplete."
    tell(f"{count} trade{'s' if count != 1 else ''} to review for {day}" if count else f"No trades suggested for {day}", text + ("" if short or count else " Doing nothing is a normal result."), "good" if count else "info")


def _for(session: str, mode: str, picks: list[dict]) -> tuple[int, str]:
    stage, name = f"plans:{mode}", "TEST" if mode == "test" else "Real money"
    store.begin(session, stage)
    if mode == "power" and not kite.connected():
        store.end(session, stage, "waiting", "Zerodha is not signed in")
        return 0, "Real money: sign in to Zerodha before 9:15 am and Skymoney will prepare those trades too."
    try:
        acct = accounts.read(mode, _lookup)
        if acct["cash"] < proposals.LEAST_CASH:
            text = f"{rupees(acct['cash'])} cash is below {rupees(proposals.LEAST_CASH)}, so nothing was prepared"
            store.end(session, stage, "skipped", text)
            return 0, f"{name}: {text}."
        held = [h for h in acct["held"] if h["kind"] in ("equity", "etf")]
        sells = proposals.sales(scanner.review(held), acct) if held else []
        new, left = proposals.fit(mode, picks, acct)
        proposals.save(session, mode, [*sells, *new])
        shorts, buys = [x for x in new if x.get("short")], [x for x in new if not x.get("short")]
    except scanner.Stopped:
        store.end(session, stage, "stopped", "You stopped it")
        raise
    except kite.KiteError as exc:
        store.end(session, stage, "waiting", str(exc))
        return 0, f"Real money: {exc}."
    except Exception as exc:
        log.exception("Automation, trades for %s", mode)
        store.end(session, stage, "failed", str(exc)[:300] or type(exc).__name__)
        return 0, f"{name}: the trades could not be prepared."
    store.end(session, stage, "done", "", {"cash": acct["cash"], "total": acct["total"], "held": len(acct["held"]), "left_out": left})
    parts = [f"{len(xs)} to {word} ({', '.join(x['symbol'] for x in xs)})" for xs, word in ((buys, "buy"), (sells, "sell"), (shorts, "sell short for the same day")) if xs]
    return len(new) + len(sells), f"{name}: {' and '.join(parts) or 'nothing fits'}."


def _late_half(at: datetime) -> str | None:
    """Real trades that were waiting for the Zerodha sign-in."""
    if "power" not in proposals.modes() or not kite.connected():
        return None
    for session in dict.fromkeys((session_for(at, True), session_for(at))):
        half, whole = store.run(session, "plans:power"), store.run(session, "research")
        if half and half["status"] == "waiting" and time.time() - half["ended"] > 30 and whole and whole["status"] == "done" and whole["body"].get("view", ranges.LONG) == scanner.mood():
            return session
    return None


def mood_changed() -> None:
    """Suggestions of the other mood are taken back, also approved ones, as long as they were
    not sent. Holdings and orders on their way are left alone."""
    gone = [p for p in store.plans(None, *store.OPEN) if (p["side"] == "BUY" or p["body"].get("short")) and proposals.is_day(p["body"]) != proposals.day_mood()]
    for p in gone:
        store.mark(p["id"], store.WITHDRAWN, "You changed the mood of the engine")
    if gone:
        again = " New research follows by itself" if config.get("auto_on") else ""
        tell("Suggested trades taken back", f"{', '.join(dict.fromkeys(p['symbol'] for p in gone))}: suggested in the other mood of the engine, so not traded.{again}", "info")


def start_research(session: str) -> int:
    return scanner.job.start("night", lambda: _work(session))


# ---------- reminder and report ----------

def _remind(at: datetime) -> None:
    session = at.date().isoformat()
    if store.run(session, "reminder"):
        return
    store.end(session, "reminder", "done")
    done, todo = store.run(session, "research"), []
    if not done or done["status"] != "done":
        todo.append(f"There is no research for today{': ' + done['note'] if done and done['note'] else ''}")
    open_, approved = store.plans(session, "waiting"), store.plans(session, "approved")
    if open_:
        todo.append(f"{len(open_)} trade{'s' if len(open_) > 1 else ''} still wait{'s' if len(open_) == 1 else ''} for your answer")
    if any(p["mode"] == "power" for p in approved):
        try:
            kite.funds()  # yesterday's sign-in ends in the early morning, and only a request shows it
        except kite.KiteError:
            pass
        if why := execution.real_problem():
            todo.append(f"Your approved real trades cannot be sent yet: {why}")
    if todo:
        tell("Before the market opens", ". ".join(todo) + ".", "warn")


def _news_day(at: datetime) -> None:
    """On a day without trading: one reminder to read the news about what you hold."""
    if market_days.is_session(at.date()) or at.time() < NEWS_FROM or store.run(at.date().isoformat(), "news"):
        return
    held = {}
    for mode in ("test", *(["power"] if kite.connected() else [])):
        try:
            held[mode] = {h["symbol"] for h in accounts.read(mode, _lookup)["held"] if h["kind"] in ("equity", "etf")}
        except kite.KiteError:
            continue
    due = sorted({s for mode, names in held.items() for s in reviews.due(mode, names)})
    if not due:
        return
    store.end(at.date().isoformat(), "news", "done")
    tell("Read the news about your holdings", f"The market is closed today, but news still comes out. Open Portfolio and press Reanalyze all to search the news about {', '.join(due[:8])}{' and others' if len(due) > 8 else ''}.")


def report(session: str) -> dict:
    """The day in numbers. It only reads: positions stay open as planned."""
    ps, out = store.plans(session), {"accounts": {}}
    out["trades"] = [{k: p[k] for k in ("id", "mode", "symbol", "side", "status", "filled", "fill", "note")} for p in ps]
    out["count"] = {s: sum(p["status"] == s for p in ps) for s in ("done", "closed", "sent", "unsure", "skipped", "failed", "rejected", "expired", "waiting", "approved", store.BY_HAND)}
    for mode in dict.fromkeys([*proposals.modes(), *(p["mode"] for p in ps)]):
        try:
            a = accounts.read(mode, _lookup)
            out["accounts"][mode] = {"total": round(a["total"], 2), "cash": round(a["cash"], 2), "held": [{"symbol": h["symbol"], "qty": h["qty"], "pnl_pct": round(100 * (h["price"] / h["avg"] - 1), 2) if h["avg"] else None,
                                     "stop": h["stop"], "target": h["target"]} for h in a["held"]]}
        except Exception as exc:
            out["accounts"][mode] = {"error": str(exc) if isinstance(exc, kite.KiteError) else "Could not be read"}
    return out


def make_report(session: str) -> None:
    out = report(session)
    n, lines = out["count"], []
    for p in out["trades"]:
        if p["status"] in ("done", "closed", store.BY_HAND, "failed", "unsure", "sent") or p["status"] == "skipped" and p["note"]:
            lines.append(f"{'TEST' if p['mode'] == 'test' else 'Real'} {p['symbol']}: {p['note']}")
    for mode, a in out["accounts"].items():
        name = "TEST" if mode == "test" else "Real"
        lines.append(f"{name} account: {a['error']}" if "error" in a else f"{name} account: {rupees(a['total'])}, {len(a['held'])} holding{'s' if len(a['held']) != 1 else ''}, all left open")
    store.end(session, "report", "done", "", out)
    tell(f"Today: {n['done'] + n['closed']} done, {n['skipped'] + n['failed'] + n['expired']} not done", ". ".join(lines) + ".", "bad" if n["failed"] or n["unsure"] else "info")


# ---------- the loop ----------

def step(at: datetime) -> None:
    """Everything that is due at this moment."""
    global _recovered, _days
    if not _recovered:
        _recovered = True
        execution.recover(tell)
    today, on = at.date(), config.get("auto_on")
    last_call = market_days.is_session(today) and at >= market_days.at(today, config.get("auto_until"))
    execution.follow(_lookup, tell, last_call)  # also with the automation off: what was sent must be followed
    if market_days.is_session(today):
        execution.close_day(_lookup, tell, at)  # a same-day trade must end today, whatever the switches say
    for p in store.expire():
        tell(f"{execution.MONEY[p['mode']]}: {p['symbol']} was not {proposals.verb(p)}", p["note"], "warn")
    _news_day(at)
    if not on:
        return
    if time.monotonic() - _days > 6 * 3600 or not _days:
        _days = time.monotonic()
        market_days.refresh()
        recorder.tidy()
    if market_days.is_session(today):
        session = today.isoformat()
        for p in store.plans(session, "approved") if at.time() < clock.CLOSE else []:
            recorder.want(p["symbol"])
        if market_days.at(today, REMIND) <= at < market_days.at(today, "09:15"):
            _remind(at)
        execution.pass_over(_lookup, tell, at)
        if market_days.at(today, REPORT) <= at < market_days.at(today, REPORT_END) and not store.run(session, "report") and (store.plans(session) or store.run(session, "research")):
            make_report(session)
    if scanner.job.snapshot()["running"]:
        return  # the app does one long job at a time, and yours goes first
    if session := research_due(at):
        start_research(session)
    elif session := _late_half(at):
        found = store.run(session, "research")["body"]
        scanner.job.start("night", lambda: _suggest(session, found, ("power",)))


def loop(stop: threading.Event) -> None:
    while not stop.wait(4):
        try:
            step(clock.now())
        except Exception as exc:
            log.warning("Automation: %s", type(exc).__name__, exc_info=True)


def start(stop: threading.Event, lookup, push) -> None:
    global _lookup, _push
    _lookup, _push = lookup, push
    from ..data import feeds
    if recorder.see not in feeds.listeners:
        feeds.listeners.append(recorder.see)
    threading.Thread(target=loop, args=(stop,), daemon=True).start()


# ---------- what the screen shows ----------

def doing(at: datetime | None = None) -> str:
    """One line for the icon's menu and the page."""
    at = at or clock.now()
    if not config.get("auto_on"):
        return "Automation is off"
    snap = scanner.job.snapshot()
    if snap["running"] and snap["kind"] == "night":
        return "Researching now"
    today = at.date()
    left = store.plans(today.isoformat(), "approved") if market_days.is_session(today) else []
    if left and at < market_days.at(today, proposals.until()):
        return f"{len(left)} approved trade{'s' if len(left) > 1 else ''} to send today"
    day = market_days.next_session(at)
    when, done = market_days.at(market_days.session_before(day), config.get("auto_time")), store.run(day.isoformat(), "research")
    if done and done["status"] == "done":
        n = len(store.plans(day.isoformat(), "waiting"))
        return f"{n} trade{'s' if n > 1 else ''} to review" if n else f"Ready for {proposals.day_name(day.isoformat())}"
    if done and done["status"] == "waiting":
        return "Waiting for NSE's prices"
    return f"Next research: {when:%A} {when.strftime('%I:%M %p').lstrip('0').lower()}" if at < when else "Research starts in a moment"

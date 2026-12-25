"""Runs a section scan end to end and keeps the result in memory for the screen."""

from __future__ import annotations

import math
import threading
import time
from datetime import date, timedelta

import pandas as pd

from . import backtest, brain, clock, config
from .analysis import ensemble, fundamentals, income, plan
from .broker.costs import round_trip
from .data import feeds, funds, past, prices, universe

TYPICAL_TRADE = 50_000.0
NIFTY_FUND = "NIFTYBEES"  # keeps its dividends, so its price shows what an index investor really earned


class Scan:
    """One finished scan. Everything the detail view needs is already computed."""

    def __init__(self):
        self.segment, self.rows, self.items, self.panel, self.signals, self.calib = "", [], {}, None, None, None
        self.health: dict[str, dict] = {}
        self.at = 0.0


class Stopped(Exception):
    """The user pressed Stop."""


class Job:
    """A single background task with progress the screen can poll."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "kind": "", "text": "", "done": 0, "total": 0, "error": "", "stopped": False, "id": 0}
        self.stopping = False

    def start(self, kind: str, work) -> int:
        with self.lock:
            if self.state["running"]:
                raise RuntimeError("Something is already running. Let it finish first")
            self.state = {"running": True, "kind": kind, "text": "Starting", "done": 0, "total": 0, "error": "", "stopped": False, "id": self.state["id"] + 1}
            self.stopping = False

        def body():
            error, stopped = "", False
            try:
                work()
            except Stopped:
                stopped = True
            except Exception as exc:
                import logging
                logging.getLogger("skymoney").exception("%s failed", kind)
                error = str(exc)[:300] or type(exc).__name__
            with self.lock:
                self.state.update(running=False, error=error, stopped=stopped, text="")
        threading.Thread(target=body, daemon=True).start()
        return self.state["id"]

    def stop(self) -> None:
        self.stopping = True

    def say(self, text: str):
        if self.stopping:
            raise Stopped
        with self.lock:
            self.state.update(text=text, done=0, total=0)

    def tick(self, done: int, total: int):
        if self.stopping:
            raise Stopped
        with self.lock:
            self.state.update(done=done, total=total)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)


job = Job()
current = Scan()
last_backtest: dict = {}
last_fetch: dict = {}
notes: dict[str, dict] = {}  # AI answers by symbol


def cost_of(kind: str, product="CNC") -> float:
    return round_trip(kind, product, TYPICAL_TRADE, config.get("slippage_bps"))


def _live_price(item, quotes, frame):
    q = quotes.get(item["symbol"])
    last = float(frame["close"].iloc[-1])
    if q and q.ts > pd.Timestamp(frame.index[-1]).tz_localize(clock.IST).timestamp() and 0.6 < q.price / last < 1.6:
        return q.price, 100 * (q.price / q.prev_close - 1) if q.prev_close else 0.0
    prev = float(frame["close"].iloc[-2]) if len(frame) > 1 else last
    return last, 100 * (last / prev - 1)


def fetch_market() -> None:
    job.say("Downloading the latest lists from NSE and AMFI")
    report = universe.refresh(job.tick)
    last_fetch.clear()
    last_fetch.update(report)


def scan(segment: str, count: int, sector: str, owned: dict[str, dict], symbol: str = "") -> None:
    """Analyse the top `count` of a section, or one `symbol` among its neighbours."""
    job.say("Choosing the companies" if segment != "mf" else "Ranking funds against their categories")
    items = universe.around(segment, symbol) if symbol else universe.pick(segment, count, sector)[0]
    if not items:
        raise RuntimeError("Nothing matches that filter")
    s = Scan()
    s.segment = segment
    s.items = {i["symbol"]: i for i in items}
    if segment == "mf":
        s.rows = _scan_funds(items, owned)
    elif segment == "bond":
        s.rows = _scan_bonds(items, s, owned)
    else:
        _scan_market(items, s, owned)
    s.at = time.time()
    global current
    current = s
    notes.clear()


def _scan_market(items, s: Scan, owned) -> None:
    job.say("Loading 5 years of prices")
    s.panel = prices.load_panel([i["symbol"] for i in items], progress=job.tick)
    items = [i for i in items if i["symbol"] in s.panel.close.columns and pd.notna(s.panel.close[i["symbol"]].iloc[-1])]
    if s.segment != "etf":
        job.say("Reading company accounts")
        s.health = fundamentals.assess_many(items, job.tick)
        learned = {}
        for i in items:  # NSE leaves many new and tiny companies unclassified
            if i["sector"] == "Unclassified" and s.health[i["symbol"]].get("sector"):
                learned[i["symbol"]] = s.health[i["symbol"]]["sector"]
                i["sector"] = universe.YAHOO_SECTORS.get(learned[i["symbol"]], learned[i["symbol"]])
        universe.learn_sectors(learned)
    job.say("Running 20 strategies")
    s.signals = ensemble.build(s.panel)
    s.calib = ensemble.calibrate(s.panel, s.signals, cost_of(items[0]["kind"]))
    # Free delayed prices arrive one stock at a time, too slowly for huge scans.
    quotes = feeds.quotes(items) if feeds.active().realtime or (clock.is_session_time() and len(items) <= 300) else {}
    navs = funds.nav_by_isin() if s.segment == "etf" else {}
    job.say("Working out targets and stops")
    for n, item in enumerate(items):
        s.rows.append(_row(s, item, quotes, navs, owned.get(item["symbol"])))
        job.tick(n + 1, len(items))
    s.rows.sort(key=lambda r: (-r["buy"], -(r["plan"] or {}).get("ev_pct", -99)))


def _row(s: Scan, item: dict, quotes, navs, own) -> dict:
    symbol = item["symbol"]
    f = s.panel.frame(symbol)
    price, day = _live_price(item, quotes, f)
    turnover = float((f["close"] * f["volume"]).iloc[-20:].mean())
    unit = plan.atr_last(f)
    health = s.health.get(symbol) or {"verdict": "Fund", "score": None, "flags": []}
    past = s.calib.lookup(float(s.signals.composite[symbol].fillna(0).iloc[-1]))
    if s.segment == "etf":
        style, why = "swing", "ETF: spread across many companies, suited to swings of a few weeks or longer"
    else:
        style, why = plan.choose_style(health["verdict"], 100 * unit / price, turnover, item["series"])
    zones = plan.levels(f, price)
    made = plan.make(f, symbol, price, style, past["mean"], cost_of(item["kind"], "MIS" if style == "intraday" else "CNC"), zones, config.get("futures"))
    bull, bear, hold = (float(x[symbol].iloc[-1]) for x in (s.signals.bull, s.signals.bear, s.signals.hold))
    warnings = list(health["flags"][:3])
    premium = None
    if s.segment == "etf" and navs.get(item["isin"]):
        premium = 100 * (item["close"] / navs[item["isin"]] - 1)
        if abs(premium) > 1:
            warnings.append(f"Trades {abs(premium):.1f}% {'above' if premium > 0 else 'below'} the value of what it holds")
            # Funds drift back to what they hold, as ETF arbitrage desks ensure.
            shift = min(0.25, abs(premium) / 20)
            bull, bear = (bull, bear + shift) if premium > 0 else (bull + shift, bear)
    if len(f) < 120:
        warnings.append(f"Only {len(f)} days of trading history: signals are weak evidence")
    if item["series"] == "BE":
        warnings.append("Trade-to-trade stock: intraday is not allowed")
    if turnover < 2e7:
        warnings.append("Thin trading: large orders will move the price")
    buy, sell = ensemble.split_votes(bull, bear)
    row = {"symbol": symbol, "name": item["name"], "sector": item["sector"], "kind": item["kind"], "price": round(price, 2), "day": round(day, 2),
           "mcap": item.get("mcap", 0), "turnover": turnover, "atr_pct": round(100 * unit / price, 2), "health": health["verdict"], "health_score": health["score"],
           "buy": buy, "sell": sell, "hold": None, "hit": round(100 * past["hit"], 1), "base": round(100 * past["base"], 1), "style": style, "style_why": why,
           "plan": made, "warnings": warnings, "premium": None if premium is None else round(premium, 2), "owned": bool(own), "bars": len(f),
           "listed": item.get("listed", ""), "spark": [round(float(x), 2) for x in f["close"].iloc[-60:]]}
    if own:
        advice = plan.manage(f, price, own["avg"], own["qty"], own.get("stop"), own.get("target"), zones, own.get("weight", 0), config.get("max_position_pct"))
        row["buy"], row["hold"], row["sell"] = ensemble.three_way(bull, bear, hold, advice["extra_sell"], advice["extra_hold"])
        if row["sell"] > max(row["buy"], row["hold"]):
            advice["sell_part"], advice["sell_qty"] = 1.0, int(own["qty"])
        row["advice"] = {**advice, "qty": own["qty"], "avg": own["avg"]}
    row["action"], row["action_why"] = _action(row)
    return row


def _action(r: dict) -> tuple[str, str]:
    """The headline word, with the reason it was chosen."""
    if r["owned"]:
        a = r["advice"]
        if r["sell"] > max(r["buy"], r["hold"]):
            return "SELL", a["notes"][0]
        if a["sell_part"] >= 1:
            return "SELL", a["notes"][0]
        if a["sell_qty"] > 0:
            return "PART SELL", a["notes"][0]
        return ("ADD", "Signals still favour buying") if r["buy"] >= max(r["hold"], r["sell"]) and r["buy"] >= 50 else ("HOLD", a["notes"][0])
    need, p = config.get("min_buy_pct"), r["plan"]
    if r["kind"] == "etf" and (r["sector"] == "Liquid" or r["atr_pct"] < 0.15):
        return "WATCH", "Cash-like fund: a place to park idle money, not a swing trade"
    if r["buy"] < 50:
        return "AVOID", "More strategies vote sell than buy"
    if r["health"] == "Weak" and r["turnover"] < 2e7:
        return "AVOID", "Weak company with thin trading"
    if not p:
        return "WATCH", "No entry offers enough reward for its risk"
    if p["ev_pct"] <= 0:
        return "WATCH", "Votes are positive, but costs eat the expected gain"
    if r["buy"] < need:
        return "WATCH", f"Buy votes are below your {need}% bar"
    return "BUY", r["style_why"]


def _scan_bonds(items, s: Scan, owned) -> list[dict]:
    job.say("Comparing yields")
    try:
        s.panel = prices.bond_panel([i["symbol"] for i in items])
    except RuntimeError:
        s.panel = None
    out, judged = [], income.judge_bonds(items)
    for i in items:
        j = judged[i["symbol"]]
        out.append(_income_row(i, j["buy"], owned.get(i["symbol"]), {"bond": j}, "Hold to maturity, or until it turns expensive", j["notes"]))
    return sorted(out, key=lambda r: -r["buy"])


def _scan_funds(items, owned) -> list[dict]:
    job.say("Loading fund histories")
    history = funds.histories([i["symbol"][2:] for i in items], job.tick)
    out = []
    for i in items:
        j = income.judge_fund(i, history[i["symbol"][2:]])
        if j:
            note = [f"Beats {j['rank']}% of its category", f"{j['cagr']}% a year over {j['years']} years, worst fall {j['fall']}%"]
            if j["good_years"] is not None:
                note.append(f"{j['good_years']}% of its one-year stretches beat a fixed deposit")
            out.append(_income_row(i, j["buy"], owned.get(i["symbol"]), {"fund": j}, "Years, ideally through a monthly SIP", note))
    return sorted(out, key=lambda r: -r["buy"])


def _income_row(i, buy, own, extra, why, notes_) -> dict:
    row = {"symbol": i["symbol"], "name": i["name"], "sector": i["sector"], "kind": i["kind"], "price": i["close"], "day": None, "mcap": 0,
           "turnover": i["turnover"], "atr_pct": None, "health": "", "health_score": None, "buy": buy, "sell": 100 - buy, "hold": None, "hit": None, "base": None,
           "style": "income", "style_why": why, "plan": None, "warnings": [], "premium": None, "owned": bool(own), "bars": 0, "listed": "", "spark": [],
           "notes": notes_, **extra}
    if own:
        lean = (buy - 50) / 50
        row["buy"], row["sell"] = round(max(0, lean) * 60), round(max(0, -lean) * 60)
        row["hold"] = 100 - row["buy"] - row["sell"]
        row["action"], row["action_why"] = ("SELL", notes_[0]) if row["sell"] > row["hold"] else ("HOLD", notes_[0])
    else:
        row["action"] = "BUY" if buy >= config.get("min_buy_pct") else "WATCH" if buy >= 45 else "AVOID"
        row["action_why"] = notes_[0]
    return row


def find_row(symbol: str) -> dict | None:
    return next((r for r in current.rows if r["symbol"] == symbol), None)


def _facts(row: dict) -> dict:
    """What the AI sees: public market facts, never your holdings or balance."""
    symbol, h = row["symbol"], current.health.get(row["symbol"], {})
    return {"company": row["name"], "sector": row["sector"], "price": row["price"], "buy_votes_pct": row["buy"],
            "past_hit_rate_pct": row["hit"], "average_hit_rate_pct": row["base"], "business_health": row["health"], "health_scores": h.get("pillars", {}),
            "accounts": {m[0]: f"{m[1]}{m[2]}" for m in h.get("metrics", []) if m[1] is not None}, "warnings": row["warnings"],
            "strategies": {v["label"]: v["score"] for v in ensemble.votes(current.signals, symbol) if v["score"] is not None and abs(v["score"]) > 0.3},
            "plan": {k: row["plan"][k] for k in ("label", "entry", "stop", "target", "rr", "days")} if row["plan"] else None,
            "headlines": [f"{n['date']}: {n['title']}" for n in fundamentals.headlines(symbol)[:5]] if row["kind"] == "equity" else []}


def ask_ai(symbol: str) -> dict:
    row = find_row(symbol)
    if not row or not current.signals:
        raise brain.BrainError("Scan this section first")
    if symbol in notes:
        return notes[symbol]
    p, zones = row["plan"], plan.levels(current.panel.frame(symbol), row["price"])
    stops, targets = [], []
    if p:  # choices stay close to the computed plan, and always on the right side
        stops = [p["stop"]] + [plan.tick(z["price"] - 0.25 * zones["atr"]) for z in zones["support"]]
        targets = [p["target"]] + [plan.tick(z["price"] - 0.1 * zones["atr"]) for z in zones["resistance"]]
        risk, gain = p["entry"] - p["stop"], p["target"] - p["entry"]
        stops = [x for i, x in enumerate(stops) if i == 0 or 0.6 * risk <= p["entry"] - x <= 1.4 * risk][:4]
        targets = [x for i, x in enumerate(targets) if i == 0 or 0.6 * gain <= x - p["entry"] <= 1.4 * gain][:4]
    out = brain.explain(_facts(row), stops, targets)
    if p and out["stop"] and out["target"]:
        rr = (out["target"] - p["entry"]) / (p["entry"] - out["stop"])
        out["rr"] = round(rr, 2)
        if rr < plan.STYLES[p["style"]].min_rr:
            out["stop"] = out["target"] = None  # reward too small for the risk
    out["buy"] = max(1, min(99, row["buy"] + out["tilt"]))
    out["headlines"] = fundamentals.headlines(symbol)[:5] if row["kind"] == "equity" else []
    notes[symbol] = out
    return out


def warm_ai() -> None:
    """After a scan, prepare the AI view for the strongest few in the background."""
    n, stamp = config.get("ai_auto_top"), current.at
    if not config.get("ai_enabled") or not n or not current.signals:
        return
    for row in [r for r in current.rows if r["action"] in ("BUY", "SELL", "PART SELL", "ADD")][:n]:
        if current.at != stamp:
            return
        try:
            ask_ai(row["symbol"])
        except brain.BrainError:
            return


def detail(symbol: str) -> dict:
    row = find_row(symbol)
    if not row:
        raise ValueError("Scan this section first")
    out = {"row": row, "ai": notes.get(symbol)}
    if current.panel is not None and symbol in current.panel.close.columns:
        f = current.panel.frame(symbol).iloc[-260:]
        out["candles"] = [[d.date().isoformat(), *(round(float(x), 2) for x in v[:4]), int(v[4])] for d, v in zip(f.index, f.to_numpy())]
    if current.signals:
        f = current.panel.frame(symbol)
        out["votes"] = ensemble.votes(current.signals, symbol)
        out["zones"] = plan.levels(f, row["price"])
        out["health"] = current.health.get(symbol)
        edge = current.calib.lookup(float(current.signals.composite[symbol].fillna(0).iloc[-1]))
        out["edge"] = {"hit": round(100 * edge["hit"], 1), "base": round(100 * edge["base"], 1), "mean": round(100 * edge["mean"], 2), "samples": edge["samples"]}
        out["plans"] = {}
        for key in plan.STYLES:
            if key == "intraday" and current.items[symbol]["series"] != "EQ":
                continue
            made = plan.make(f, symbol, row["price"], key, edge["mean"], cost_of(row["kind"], "MIS" if key == "intraday" else "CNC"), out["zones"], config.get("futures"))
            if made:
                out["plans"][key] = made
    return out


def _stretches(first: int, last: int) -> list[tuple[int, int]]:
    """Years split into runs of about five, so that a long test fits in memory."""
    out = []
    while last - first >= 6:
        out.append((first, first + 4))
        first += 5
    return [*out, (first, last)]


def _backtest_years(segment: str, count: int, sector: str, options: dict, years: tuple[int, int]) -> None:
    """The backtest over whole calendar years. Each stretch learns from the year before it."""
    today, sized = clock.now().date(), segment in universe.SIZE
    end = min(date(years[1], 12, 31), today)
    job.say("Choosing the companies")
    if sized:
        tags = {i["symbol"]: i["sector"] for s in universe.SIZE for i in universe.members(s)} if sector else {}
        parts, kind = past.groups(segment, count, tags, sector), "equity"
    else:
        items, _ = universe.pick(segment, count, sector)
        parts, kind = [(date(2007, 1, 1), [i["symbol"] for i in items])], items[0]["kind"] if items else "equity"
    base = prices.load_since_2007([prices.INDEX, NIFTY_FUND], end)
    if len(base) < 2:
        raise RuntimeError("Could not load NIFTY 50 history. Check your internet connection.")
    index, fund = past.nifty(base[prices.INDEX]["close"]), past.nifty(base[NIFTY_FUND]["adj"])
    rules = backtest.Rules(capital=config.get("test_capital"), slippage_bps=config.get("slippage_bps"), max_pct=config.get("max_position_pct"), kind=kind, **options)
    done, covers, wanted = [], [], set()
    runs = _stretches(*years)
    for a, b in runs:
        label = f"{a} to {b}: " if len(runs) > 1 else ""
        begin, stop = pd.Timestamp(a, 1, 1), min(pd.Timestamp(b, 12, 31), pd.Timestamp(end))
        lo = max(0, int(index.index.searchsorted(begin)) - backtest.WARMUP)
        window = index.iloc[lo:int(index.index.searchsorted(stop, side="right"))]
        if len(window) < backtest.WARMUP + 40:
            raise RuntimeError("Choose a period with at least two months of trading in it")
        use = [x for x in past.current(parts, window.index[0].date()) if x[0] <= stop.date()]
        symbols = list(dict.fromkeys(s for _, found in use for s in found))
        gone = past.left_prices(symbols) if sized else {}
        job.say(f"{label}Loading prices for {len(symbols)} companies")
        live = [s for s in symbols if s not in gone]
        got = prices.load_since_2007(live, end, job.tick)
        frames = {s: x for s in live if (x := past.repaired(s, got.get(s)) if sized else got.get(s)) is not None}
        frames = {s: f[(f.index >= window.index[0]) & (f.index <= stop)] for s, f in ({s: prices._join_events(f) for s, f in frames.items()} | gone).items()}
        frames = {s: f for s, f in frames.items() if len(f) >= 20}
        if len(frames) < 8:
            raise RuntimeError(f"Only {len(frames)} of these had started trading by {b}. Choose a later start year")
        # Yahoo's NIFTY history misses a few days. Most stocks trading means it was one.
        busy = pd.concat([pd.Series(1, index=f.index) for f in frames.values()]).groupby(level=0).sum()
        days = window.index.union(busy.index[busy > 0.6 * busy.rolling(20, min_periods=1).median()])
        p = prices.panel(frames, window.reindex(days).ffill())
        if sized:
            p.member = past.table(use, p.close.index, p.close.columns)
            covers.append(past.coverage(use, p.close, p.close.index[backtest.WARMUP:]))
            wanted |= set(symbols)
        job.say(f"{label}Running 20 strategies")
        sig = ensemble.build(p)
        job.say(f"{label}Replaying history, the engine first and then each strategy")
        done.append(backtest.replay(p, sig, rules, job.tick, fund))
        del p, sig, frames, got
    cover = None
    if covers:
        total = sum(c["days"] for c in covers)
        cover = {"names": len(wanted), "missing": sorted({s for c in covers for s in c["missing"]}), "left": sorted({s for c in covers for s in c["left"]}),
                 "priced_pct": round(sum(c["priced_pct"] * c["days"] for c in covers) / total, 1), "last_list": covers[-1]["last_list"],
                 "by_value": any(c["by_value"] for c in covers), "late": (end - parts[-1][0]).days > 200}
    _publish(backtest.report(done, rules, True), segment, sector, len(wanted) or len(symbols), rules, cover, len(runs))


def _publish(result: dict, segment: str, sector: str, count: int, rules, cover, stretches: int = 1) -> None:
    result.update(segment=segment, sector=sector, count=count, at=time.time(), exits=rules.exits, cover=cover, stretches=stretches)
    if not math.isfinite(result["stats"]["cagr"]):
        raise RuntimeError("The test produced no usable result")
    last_backtest.clear()
    last_backtest.update(result)


def run_backtest(segment: str, count: int, sector: str, options: dict, years: tuple[int, int] | None = None) -> None:
    if years:
        return _backtest_years(segment, count, sector, options, years)
    job.say("Choosing the companies")
    parts, extra = None, {}
    if segment in universe.SIZE:  # the companies in the group at the time, not today's
        since = clock.now().date() - timedelta(days=5 * 366)
        tags = {i["symbol"]: i["sector"] for s in universe.SIZE for i in universe.members(s)} if sector else {}
        parts = past.current(past.groups(segment, count, tags, sector), since)
        symbols, kind = list(dict.fromkeys(s for _, found in parts for s in found)), "equity"
        extra = past.left_prices(symbols)
    else:
        items, _ = universe.pick(segment, count, sector)
        symbols, kind = [i["symbol"] for i in items], items[0]["kind"] if items else "equity"
    if len(symbols) < 8:
        raise RuntimeError("A backtest needs at least 8 companies")
    job.say(f"Loading 5 years of prices for {len(symbols)} companies" if parts else "Loading 5 years of prices")
    p = prices.load_panel([s for s in symbols if s not in extra], progress=job.tick, extra=extra)
    if len(p.symbols) < 8 or p.close.notna().sum().median() < 400:
        raise RuntimeError("These stocks do not have enough history to test")
    cover = None
    if parts:
        p.member = past.table(parts, p.close.index, p.close.columns)
        cover = past.coverage(parts, p.close, p.close.index[backtest.WARMUP:])
        cover["late"] = (p.close.index[-1].date() - parts[-1][0]).days > 200
    job.say("Running 20 strategies")
    sig = ensemble.build(p)
    rules = backtest.Rules(capital=config.get("test_capital"), slippage_bps=config.get("slippage_bps"), max_pct=config.get("max_position_pct"), kind=kind, **options)
    fund = prices.load([NIFTY_FUND]).get(NIFTY_FUND)
    job.say("Replaying history, the engine first and then each strategy")
    result = backtest.lab(p, sig, rules, job.tick, fund["close"] if fund is not None and len(fund) > 1000 else None)
    _publish(result, segment, sector, len(p.symbols), rules, cover)

"""Trades, runs, the log and the bell, all in the database, so an answer given at night is
still there after a restart.

A trade is sealed: a fingerprint of everything that matters in it (share, side, quantity,
price range, stop, target, expiry). Approving stores that fingerprint. If anything is
changed later, the approval no longer fits and the trade cannot be sent.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time

from .. import db

log = logging.getLogger("skymoney")
SEALED = ("symbol", "side", "qty", "entry_low", "entry_high", "stop", "target", "period")
OPEN = ("waiting", "approved")  # not sent yet
WITHDRAWN = "withdrawn"  # taken back because the mood of the engine changed. It may be suggested again
BY_HAND = "hand"  # you placed the order for it yourself, so the automation leaves it alone
BUSY = ("sending", "sent", "unsure")  # on its way, or somewhere at the broker
changed = 0.0  # moves whenever something here does, so that the screen knows when to look


class PlanError(ValueError):
    pass


def _touch() -> None:
    global changed
    changed = time.time()


def note(event: str, plan: str | None = None, **detail) -> None:
    """One line in the log. The database refuses to change or delete these."""
    with db.tx() as c:
        c.execute("INSERT INTO auto_log(at,plan,event,detail) VALUES(?,?,?,?)", (time.time(), plan, event, json.dumps(detail)))


# ---------- the bell ----------

def ring(title: str, text: str, tone: str = "info") -> int:
    with db.tx() as c:
        number = c.execute("INSERT INTO bell(at,title,text,tone) VALUES(?,?,?,?)", (time.time(), title[:120], text[:1000], tone)).lastrowid
        c.execute("DELETE FROM bell WHERE id<=?", (number - 200,))
    _touch()
    return number


def bell(count: int = 40) -> list[dict]:
    return db.rows("SELECT * FROM bell ORDER BY id DESC LIMIT ?", (count,))


def unseen() -> int:
    return db.one("SELECT COUNT(*) AS n FROM bell WHERE seen=0")["n"]


def seen() -> None:
    with db.tx() as c:
        c.execute("UPDATE bell SET seen=1 WHERE seen=0")
    _touch()


# ---------- runs: each stage happens once for a trading day ----------

def run(session: str, stage: str) -> dict | None:
    found = db.one("SELECT * FROM auto_runs WHERE session=? AND stage=?", (session, stage))
    return {**found, "body": json.loads(found["body"])} if found else None


def begin(session: str, stage: str) -> int:
    """Start a stage, or start it again. Returns how many times it has been tried."""
    with db.tx() as c:
        c.execute("INSERT INTO auto_runs(session,stage,status,tries,began) VALUES(?,?,'running',1,?) ON CONFLICT(session,stage) DO UPDATE SET status='running', tries=tries+1, began=excluded.began, ended=NULL",
                  (session, stage, time.time()))
        tries = c.execute("SELECT tries FROM auto_runs WHERE session=? AND stage=?", (session, stage)).fetchone()["tries"]
    _touch()
    return tries


def end(session: str, stage: str, status: str, text: str = "", body: dict | None = None) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO auto_runs(session,stage,status,began,ended,note,body) VALUES(?,?,?,?,?,?,?) ON CONFLICT(session,stage) DO UPDATE SET status=excluded.status, ended=excluded.ended, note=excluded.note, body=COALESCE(?,body)",
                  (session, stage, status, time.time(), time.time(), text, json.dumps(body or {}), json.dumps(body) if body is not None else None))
    _touch()


def runs(count: int = 40) -> list[dict]:
    return [{**r, "body": json.loads(r["body"])} for r in db.rows("SELECT * FROM auto_runs ORDER BY began DESC LIMIT ?", (count,))]


# ---------- trades ----------

def seal(p: dict) -> str:
    parts = {"id": p["id"], "version": p["version"], "session": p["session"], "mode": p["mode"], "expires": round(p["expires"], 3), **{k: p["body"].get(k) for k in SEALED}}
    if p["body"].get("product"):  # a same-day trade. Trades sealed before there were any stay valid
        parts["product"] = p["body"]["product"]
    if p["body"].get("short"):
        parts["short"] = True
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _open(r: dict | None) -> dict | None:
    return {**r, "body": json.loads(r["body"])} if r else None


def get(plan_id: str) -> dict | None:
    return _open(db.one("SELECT * FROM auto_plans WHERE id=?", (plan_id,)))


def plans(session: str | None = None, *statuses: str) -> list[dict]:
    where, args = ["1=1"], []
    if session:
        where.append("session=?")
        args.append(session)
    if statuses:
        where.append(f"status IN ({','.join('?' * len(statuses))})")
        args += statuses
    return [_open(r) for r in db.rows(f"SELECT * FROM auto_plans WHERE {' AND '.join(where)} ORDER BY session DESC, mode DESC, made, rowid LIMIT 200", args)]  # noqa: S608  # nosec B608 - fixed text, values are bound


def propose(session: str, mode: str, body: dict, expires: float) -> tuple[str, str]:
    """Save a suggested trade. One share gets one trade a side for a trading day. A repeat with
    other numbers replaces the old one and needs a fresh approval; a rejected one stays rejected.
    Returns (id, "new" | "same" | "changed" | "kept")."""
    now = time.time()
    with db.tx() as c:
        old = _open(db.one("SELECT * FROM auto_plans WHERE session=? AND mode=? AND symbol=? AND side=?", (session, mode, body["symbol"], body["side"])))
        if old and old["status"] not in (*OPEN, WITHDRAWN):
            return old["id"], "kept"
        if old and old["status"] in OPEN and all(old["body"].get(k) == body.get(k) for k in (*SEALED, "product", "short")):
            return old["id"], "same"
        p = {"id": old["id"] if old else secrets.token_hex(8), "version": old["version"] + 1 if old else 1, "session": session, "mode": mode, "expires": expires, "body": body}
        values = (p["id"], session, mode, body["symbol"], body["side"], p["version"], "waiting", now, expires, json.dumps(body), seal(p))
        c.execute("INSERT OR REPLACE INTO auto_plans(id,session,mode,symbol,side,version,status,made,expires,body,seal) VALUES(?,?,?,?,?,?,?,?,?,?,?)", values)
        note("changed" if old else "suggested", p["id"], mode=mode, session=session, version=p["version"], seal=values[-1], was=old["status"] if old else None, **{k: body.get(k) for k in SEALED})
    _touch()
    return p["id"], "changed" if old else "new"


def approve(plan_id: str, version: int) -> dict:
    p = get(plan_id)
    if not p:
        raise PlanError("That trade is not in the list any more")
    if p["version"] != version:
        raise PlanError("This trade was changed since you opened it. Read it again, then approve it")
    if p["status"] != "waiting":
        raise PlanError({"approved": "Already approved", "rejected": "You rejected this trade, so it cannot be approved", "expired": "This trade has expired"}.get(p["status"], "This trade can no longer be approved"))
    if time.time() >= p["expires"]:
        raise PlanError("This trade has expired")
    if seal(p) != p["seal"]:
        raise PlanError("This trade does not match its seal, so it cannot be approved")
    with db.tx() as c:
        if c.execute("UPDATE auto_plans SET status='approved', approved_seal=seal, decided=?, note='' WHERE id=? AND version=? AND status='waiting'", (time.time(), plan_id, version)).rowcount != 1:
            raise PlanError("This trade was changed at the same moment. Read it again")
        note("approved", plan_id, version=version, seal=p["seal"])
    _touch()
    return get(plan_id)


def reject(plan_id: str) -> dict:
    """For good. An approval can be taken back this way until the order is on its way."""
    with db.tx() as c:
        if c.execute("UPDATE auto_plans SET status='rejected', approved_seal=NULL, decided=? WHERE id=? AND status IN ('waiting','approved')", (time.time(), plan_id)).rowcount != 1:
            raise PlanError("This trade can no longer be rejected")
        note("rejected", plan_id)
    _touch()
    return get(plan_id)


def claim(plan_id: str, tag: str = "") -> dict | None:
    """Mark an approved trade as being sent, before anything is sent. Only one caller can win,
    and a trade that was changed after its approval, or has expired, is refused."""
    p = get(plan_id)
    if not p or p["status"] != "approved" or not p["approved_seal"] or p["approved_seal"] != seal(p) or time.time() >= p["expires"]:
        return None
    with db.tx() as c:
        if c.execute("UPDATE auto_plans SET status='sending', sent=?, tag=? WHERE id=? AND status='approved' AND approved_seal=?", (time.time(), tag, plan_id, p["approved_seal"])).rowcount != 1:
            return None
        note("sending", plan_id, tag=tag)
    _touch()
    return get(plan_id)


def for_share(symbol: str, mode: str) -> list[dict]:
    """The open trades of one share, for its own page: this account first, approved ones first."""
    now = time.time()
    return sorted((p for p in plans(None, *OPEN) if p["symbol"] == symbol and now < p["expires"]), key=lambda p: (p["mode"] != mode, p["status"] != "approved"))


def take_over(mode: str, symbol: str, side: str, short: bool = False) -> list[str]:
    """You are placing this order yourself, so the automation must not send it as well. Called
    before your order goes out. Returns the trades taken over."""
    out = []
    for p in plans(None, "approved", "sending"):
        if (p["mode"], p["symbol"], p["side"], bool(p["body"].get("short"))) != (mode, symbol, side, short):
            continue
        with db.tx() as c:
            if p["status"] == "sending" or c.execute("UPDATE auto_plans SET status=?, note='You placed this order yourself', done=? WHERE id=? AND status='approved'", (BY_HAND, time.time(), p["id"])).rowcount != 1:
                raise PlanError("The automation is sending this trade at this moment. Look at the Automation page before you order it again")
            note("placed by hand", p["id"])
        out.append(p["id"])
    if out:
        _touch()
    return out


def give_back(ids: list[str]) -> None:
    """Your own order was refused, so the approval counts again."""
    for i in ids:
        with db.tx() as c:
            c.execute("UPDATE auto_plans SET status='approved', note='', done=NULL WHERE id=? AND status=?", (i, BY_HAND))
            note("given back", i)
    if ids:
        _touch()


def mark(plan_id: str, status: str, text: str = "", **columns) -> None:
    """Move a trade on. `columns` may set order_id, tag, filled and fill."""
    allowed = {k: v for k, v in columns.items() if k in ("order_id", "tag", "filled", "fill")}
    finished = status in ("done", "closed", BY_HAND, "skipped", "failed", "expired", WITHDRAWN)
    with db.tx() as c:
        extra = "".join(f", {k}=?" for k in allowed)
        c.execute(f"UPDATE auto_plans SET status=?, note=?, done=?{extra} WHERE id=?", (status, text[:500], time.time() if finished else None, *allowed.values(), plan_id))  # noqa: S608  # nosec B608 - names from the fixed list above
        note(status, plan_id, text=text, **allowed)
    _touch()


def why(plan_id: str, text: str) -> None:
    """What an approved trade is waiting for. Logged only when it changes."""
    with db.tx() as c:
        if c.execute("UPDATE auto_plans SET note=? WHERE id=? AND note!=? AND status='approved'", (text[:500], plan_id, text[:500])).rowcount:
            note("held back", plan_id, text=text)
            _touch()


def expire(now: float | None = None) -> list[dict]:
    """Close every trade whose time is over. Returns the approved ones that were never sent."""
    now, late = now or time.time(), []
    for p in plans(None, *OPEN):
        if now >= p["expires"]:
            if p["status"] == "approved":
                mark(p["id"], "skipped", p["note"] or "Skymoney was closed, or the automation was off, while the market was open")
                late.append(get(p["id"]))
            else:
                mark(p["id"], "expired", "Not answered in time")
    return late


def drop(mode: str, text: str) -> None:
    """The account behind these trades is gone, for example after a TEST reset."""
    for p in plans(None, *OPEN):
        if p["mode"] == mode:
            mark(p["id"], "skipped", text)


def history(plan_id: str) -> list[dict]:
    return [{**r, "detail": json.loads(r["detail"])} for r in db.rows("SELECT * FROM auto_log WHERE plan=? ORDER BY id", (plan_id,))]

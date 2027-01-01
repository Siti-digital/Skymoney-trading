"""Zerodha Kite Connect v3, written against the published REST documentation.

Works with the free Personal plan (orders, funds, holdings, GTT) and with the
paid Connect plan (adds prices and candles). Passwords never touch this app: you
sign in on Zerodha's own page and we receive a one-time code.

The Personal and Connect apps each keep their own key and session. Orders and
account calls use the app chosen in Settings. Prices always use Connect, the
only one that has them.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from urllib.parse import quote as urlquote

from .. import clock, config, db, edition, vault
from ..net import NetError, request

API = "https://api.kite.trade"


PLANS = {"personal": "kite_", "connect": "kite_connect_"}


def _name(part: str, plan: str | None) -> str:
    return PLANS[plan or config.get("kite_plan")] + part


def _same_app(plan: str | None) -> list[str]:
    """Plans that hold this key. An upgraded app may be saved under both."""
    key = vault.get(_name("api_key", plan))
    return [p for p in PLANS if vault.get(_name("api_key", p)) == key]


def _drop_session(plan: str | None) -> None:
    for p in _same_app(plan):
        vault.drop(_name("access_token", p))


class KiteError(Exception):
    def __init__(self, message: str, kind: str = "", status: int = 0, unknown: bool = False):
        super().__init__(message)
        self.kind, self.status = kind, status
        self.unknown = unknown  # True when an order may or may not have reached Zerodha


def _call(method: str, path: str, *, params=None, data=None, auth=True, plan: str | None = None):
    if edition.TEST_ONLY:
        raise KiteError(edition.WHY)
    headers = {"X-Kite-Version": "3"}
    plan = plan or config.get("kite_plan")  # settled once, so a call never mixes two apps
    if auth:
        key, token = vault.get(_name("api_key", plan)), vault.get(_name("access_token", plan))
        if not key or not token:
            raise KiteError("Zerodha is not connected", "TokenException")
        headers["Authorization"] = f"token {key}:{token}"
    try:
        raw = request(method, API + path, params=params, data=data, headers=headers)
        return json.loads(raw).get("data")
    except NetError as exc:
        kind = str(exc.body.get("error_type", ""))
        if kind == "TokenException":
            if auth and vault.get(_name("access_token", plan)) == token:
                _drop_session(plan)
            raise KiteError("Your Zerodha session has ended. Sign in again.", kind, exc.status) from None
        message = str(exc.body.get("message") or exc)[:300]
        raise KiteError(message, kind, exc.status, unknown=method == "POST" and (exc.status == 0 or exc.status >= 500)) from None
    except ValueError:
        raise KiteError("Zerodha sent an unreadable answer", unknown=method == "POST") from None


# ---------- sign-in ----------

def login_url(state: str, plan: str | None = None) -> str:
    key = vault.get(_name("api_key", plan))
    if not key:
        raise KiteError("Save your Kite API key first")
    return f"https://kite.zerodha.com/connect/login?v=3&api_key={urlquote(key)}&redirect_params={urlquote('state=' + state)}"


def finish_login(request_token: str, plan: str | None = None) -> dict:
    key, secret = vault.get(_name("api_key", plan)), vault.get(_name("api_secret", plan))
    if not key or not secret:
        raise KiteError("Save your Kite API key and secret first")
    if not (request_token.isalnum() and 8 <= len(request_token) <= 64):
        raise KiteError("That sign-in code is not valid")
    checksum = hashlib.sha256(f"{key}{request_token}{secret}".encode()).hexdigest()
    data = _call("POST", "/session/token", data={"api_key": key, "request_token": request_token, "checksum": checksum}, auth=False)
    for p in _same_app(plan):
        vault.put(_name("access_token", p), data["access_token"])
    return {"user": data.get("user_shortname") or data.get("user_name") or "Connected"}


def logout(plan: str | None = None) -> None:
    key, token = vault.get(_name("api_key", plan)), vault.get(_name("access_token", plan))
    if key and token:
        try:
            _call("DELETE", "/session/token", params={"api_key": key, "access_token": token}, plan=plan)
        except KiteError:
            pass
    _drop_session(plan)


def has_keys(plan: str | None = None) -> bool:
    return bool(vault.get(_name("api_key", plan)) and vault.get(_name("api_secret", plan)))


def connected(plan: str | None = None) -> bool:
    return bool(vault.get(_name("api_key", plan)) and vault.get(_name("access_token", plan)))


def forget(plan: str) -> bool:
    """Sign out and delete one app's keys. False if the password store kept any."""
    logout(plan)
    return all([vault.drop(_name(k, plan)) for k in ("access_token", "api_key", "api_secret")])


# ---------- account ----------

def funds() -> dict:
    d = _call("GET", "/user/margins/equity") or {}
    a = d.get("available") or {}
    return {"available": float(a.get("live_balance") or 0), "cash": float(a.get("cash") or 0), "net": float(d.get("net") or 0),
            "used": float((d.get("utilised") or {}).get("debits") or 0)}


def holdings() -> list[dict]:
    out = []
    for h in _call("GET", "/portfolio/holdings") or []:
        qty = int(h.get("quantity") or 0) + int(h.get("t1_quantity") or 0)
        if qty > 0:
            out.append({"symbol": plain_symbol(h["tradingsymbol"]), "tradingsymbol": h["tradingsymbol"], "exchange": h.get("exchange", "NSE"), "qty": qty,
                        "sellable": int(h.get("quantity") or 0) - int(h.get("used_quantity") or 0), "left": qty - int(h.get("used_quantity") or 0), "avg": float(h.get("average_price") or 0),
                        "price": float(h.get("last_price") or 0), "pnl": float(h.get("pnl") or 0), "isin": h.get("isin", ""), "product": "CNC",
                        "day_pct": h.get("day_change_percentage"), "day_pnl": (float(h.get("last_price") or 0) - float(h["close_price"])) * qty if h.get("close_price") else None})
    return out


def positions() -> list[dict]:
    d = _call("GET", "/portfolio/positions") or {}
    return [{"symbol": plain_symbol(p["tradingsymbol"]), "tradingsymbol": p["tradingsymbol"], "exchange": p["exchange"], "qty": int(p["quantity"]),
             "avg": float(p.get("average_price") or 0), "price": float(p.get("last_price") or 0), "pnl": float(p.get("pnl") or 0), "day_pnl": float(p.get("m2m") or 0), "product": p["product"]}
            for p in d.get("net", []) if p.get("quantity")]


def day_profit() -> float:
    """The day's profit or loss, before charges. What you held overnight counts from the last
    close. Zerodha's own figure for each position adds the day's trades to that."""
    total = 0.0
    for h in _call("GET", "/portfolio/holdings") or []:
        last, close = float(h.get("last_price") or 0), float(h.get("close_price") or 0)
        if last and close:
            total += (last - close) * (int(h.get("opening_quantity") or 0) or int(h.get("quantity") or 0) + int(h.get("t1_quantity") or 0))
    return total + sum(float(p.get("m2m") or 0) for p in (_call("GET", "/portfolio/positions") or {}).get("net", []))


def intraday() -> dict[str, int]:
    """Shares traded intraday on NSE today, and how many are open now: below zero when
    sold short, 0 once closed. One that has not filled yet is not in here."""
    d = _call("GET", "/portfolio/positions") or {}
    return {p["tradingsymbol"]: int(p.get("quantity") or 0) for p in d.get("net", []) if p.get("product") == "MIS" and p.get("exchange") == "NSE"}


def day_pnl() -> float:
    d = _call("GET", "/portfolio/positions") or {}
    return sum(float(p.get("m2m") or p.get("pnl") or 0) for p in d.get("day", []))


def orders() -> list[dict]:
    keep = ("order_id", "status", "status_message", "tradingsymbol", "exchange", "transaction_type", "order_type", "product", "variety", "quantity",
            "filled_quantity", "price", "trigger_price", "average_price", "order_timestamp", "tag")
    return [{k: o.get(k) for k in keep} for o in _call("GET", "/orders") or []]


def gtts() -> list[dict]:
    """Stop and target orders, also those of the last few days that have fired. `fired` is what Zerodha did then."""
    out = []
    for g in _call("GET", "/gtt/triggers") or []:
        legs = g.get("orders") or [{}]
        out.append({"id": g["id"], "status": g["status"], "type": g["type"], "symbol": g["condition"]["tradingsymbol"], "triggers": g["condition"]["trigger_values"],
                    "qty": legs[0].get("quantity"), "side": legs[0].get("transaction_type"), "updated": g.get("updated_at"), "fired": None})
        for n, leg in enumerate(legs):
            if leg.get("result"):
                got = leg["result"].get("order_result") or {}
                out[-1]["fired"] = {"what": "target" if n else "stop loss", "price": leg.get("price"), "order_id": str(got.get("order_id") or ""), "why": str(got.get("rejection_reason") or "")[:200]}
    return out


# ---------- instruments and prices ----------

def instruments() -> dict[str, dict]:
    """NSE symbol -> tick size and token. This list is public, no sign-in needed."""
    key = f"kite_inst:{clock.now().date()}"
    found = db.cache_get(key, 86400)
    if found is None:
        raw = request("GET", f"{API}/instruments/NSE", headers={"X-Kite-Version": "3"}, timeout=40)
        found = {r["tradingsymbol"]: {"tick": float(r["tick_size"]), "token": int(r["instrument_token"]), "lot": int(r["lot_size"])}
                 for r in csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))) if r["instrument_type"] == "EQ"}
        db.cache_put(key, found)
    return found


SUFFIXES = ("-BE", "-BZ", "-GB", "-GS", "-SM", "-ST")


def plain_symbol(tradingsymbol: str) -> str:
    return tradingsymbol[:-3] if tradingsymbol.endswith(SUFFIXES) else tradingsymbol


def trading_symbol(item: dict) -> str:
    series = item.get("series", "EQ")
    return item["symbol"] if series in ("EQ", "", None) else f"{item['symbol']}-{series}"


def quote(keys: list[str]) -> dict:
    try:
        return _call("GET", "/quote", params=[("i", k) for k in keys], plan="connect") or {}
    except KiteError as exc:
        if exc.status == 403 and exc.kind != "TokenException":
            raise NetError("This Zerodha key has no price data. Live prices need an app of type Connect (₹500 a month) at developers.kite.trade.") from None
        raise NetError(str(exc)) from None


# ---------- orders. Only broker/guard.py may call these. ----------

def place_order(tradingsymbol: str, side: str, qty: int, order_type: str, product: str, price: float | None = None, trigger: float | None = None,
                amo: bool = False, tag: str = "") -> str:
    body = {"tradingsymbol": tradingsymbol, "exchange": "NSE", "transaction_type": side, "order_type": order_type, "quantity": qty,
            "product": product, "validity": "DAY"}
    if price is not None:
        body["price"] = price
    if trigger is not None:
        body["trigger_price"] = trigger
    if order_type == "MARKET":
        body["market_protection"] = -1  # Zerodha rejects unprotected market orders
    if tag:
        body["tag"] = tag[:20]
    return str(_call("POST", f"/orders/{'amo' if amo else 'regular'}", data=body)["order_id"])


def cancel_order(variety: str, order_id: str) -> None:
    if variety not in ("regular", "amo", "co", "iceberg", "auction") or not order_id.isalnum():
        raise KiteError("Bad order reference")
    _call("DELETE", f"/orders/{variety}/{order_id}")


def resize_order(o: dict, qty: int) -> None:
    """Change how many shares a waiting order is for. Everything else stays as it was."""
    if o["variety"] not in ("regular", "amo") or not str(o["order_id"]).isalnum() or qty <= 0:
        raise KiteError("Bad order reference")
    body = {"quantity": qty, "order_type": o["order_type"], "validity": "DAY"} | {k: o[k] for k in ("price", "trigger_price") if o.get(k)}
    _call("PUT", f"/orders/{o['variety']}/{o['order_id']}", data=body)


def place_exit_gtt(tradingsymbol: str, qty: int, last: float, stop: float, stop_limit: float, target: float, replaces: int | None = None) -> int:
    """One-cancels-other: whichever of stop or target trades first sells the shares.
    `replaces` changes an existing one in place, so the shares are never unprotected."""
    leg = {"exchange": "NSE", "tradingsymbol": tradingsymbol, "transaction_type": "SELL", "quantity": qty, "order_type": "LIMIT", "product": "CNC"}
    body = {"type": "two-leg",
            "condition": json.dumps({"exchange": "NSE", "tradingsymbol": tradingsymbol, "trigger_values": [stop, target], "last_price": last}),
            "orders": json.dumps([{**leg, "price": stop_limit}, {**leg, "price": target}])}
    if replaces is not None:
        return int(_call("PUT", f"/gtt/triggers/{int(replaces)}", data=body)["trigger_id"])
    return int(_call("POST", "/gtt/triggers", data=body)["trigger_id"])


def delete_gtt(trigger_id: int) -> None:
    _call("DELETE", f"/gtt/triggers/{int(trigger_id)}")


def authorise_url(isin: str, qty: int) -> str:
    """Selling from demat needs your CDSL approval. This opens their own page."""
    plan = config.get("kite_plan")
    data, key = _call("POST", "/portfolio/holdings/authorise", data={"isin": isin, "quantity": qty} if isin else {}, plan=plan), vault.get(_name("api_key", plan)) or ""
    return f"https://kite.zerodha.com/connect/portfolio/authorise/holdings/{urlquote(key)}/{urlquote(str(data['request_id']))}"

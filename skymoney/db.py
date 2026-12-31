"""One SQLite file for cached data, the TEST account and the order log."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

import numpy as np

from .paths import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, at REAL NOT NULL, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS hist(symbol TEXT PRIMARY KEY, at REAL NOT NULL, body BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL, start REAL NOT NULL, opened REAL NOT NULL);
CREATE TABLE IF NOT EXISTS positions(symbol TEXT PRIMARY KEY, name TEXT, kind TEXT NOT NULL, product TEXT NOT NULL,
  qty REAL NOT NULL, avg REAL NOT NULL, stop REAL, target REAL, opened REAL NOT NULL, checked REAL NOT NULL, fees REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, name TEXT, kind TEXT NOT NULL,
  side TEXT NOT NULL, qty REAL NOT NULL, type TEXT NOT NULL, price REAL, product TEXT NOT NULL, stop REAL, target REAL,
  status TEXT NOT NULL, note TEXT, placed REAL NOT NULL, done REAL, fill REAL, fees REAL, pnl REAL, blocked REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS equity(day TEXT PRIMARY KEY, value REAL NOT NULL);
CREATE TABLE IF NOT EXISTS mom_pot(segment TEXT PRIMARY KEY, cash REAL NOT NULL, start REAL NOT NULL, opened REAL NOT NULL, checked TEXT NOT NULL, picks TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mom_lots(segment TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT, qty REAL NOT NULL, avg REAL NOT NULL, fees REAL NOT NULL,
  opened REAL NOT NULL, last_close REAL NOT NULL, last_day TEXT NOT NULL, PRIMARY KEY(segment, symbol));
CREATE TABLE IF NOT EXISTS mom_orders(id INTEGER PRIMARY KEY AUTOINCREMENT, segment TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT, side TEXT NOT NULL,
  qty REAL NOT NULL, ref REAL NOT NULL, ref_day TEXT NOT NULL, status TEXT NOT NULL, note TEXT, placed REAL NOT NULL, done REAL, fill REAL, fees REAL, pnl REAL);
CREATE TABLE IF NOT EXISTS mom_days(segment TEXT NOT NULL, day TEXT NOT NULL, value REAL NOT NULL, nifty REAL NOT NULL, PRIMARY KEY(segment, day));
CREATE TABLE IF NOT EXISTS bot_watch(symbol TEXT PRIMARY KEY, added REAL NOT NULL, signal TEXT NOT NULL DEFAULT '', since REAL NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT '',
  call TEXT, ended REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS bot_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, symbol TEXT NOT NULL, was TEXT NOT NULL, now TEXT NOT NULL,
  price REAL NOT NULL, buy INTEGER NOT NULL, why TEXT, ai TEXT);
CREATE TABLE IF NOT EXISTS promises(id INTEGER PRIMARY KEY AUTOINCREMENT, segment TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT, at REAL NOT NULL, day TEXT NOT NULL,
  base REAL NOT NULL, price REAL NOT NULL, stop REAL NOT NULL, target REAL NOT NULL, days INTEGER NOT NULL, p_target REAL NOT NULL, p_stop REAL NOT NULL, ev REAL NOT NULL,
  cost REAL NOT NULL, nifty REAL NOT NULL, status TEXT NOT NULL DEFAULT 'open', ended TEXT, result REAL, nifty_result REAL, path TEXT);
CREATE TABLE IF NOT EXISTS live_plans(symbol TEXT PRIMARY KEY, body TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS live_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS protect(order_id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS book_minutes(symbol TEXT NOT NULL, at INTEGER NOT NULL, n INTEGER NOT NULL, spread REAL NOT NULL, spread_max REAL NOT NULL, lean REAL NOT NULL,
  depth REAL NOT NULL, mid REAL NOT NULL, PRIMARY KEY(symbol, at));
CREATE TABLE IF NOT EXISTS book_days(symbol TEXT NOT NULL, day TEXT NOT NULL, minutes INTEGER NOT NULL, spread REAL NOT NULL, spread_high REAL NOT NULL, depth REAL NOT NULL, PRIMARY KEY(symbol, day));
CREATE TABLE IF NOT EXISTS auto_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
  began REAL NOT NULL, ended REAL, note TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '{}', UNIQUE(session, stage));
CREATE TABLE IF NOT EXISTS auto_plans(id TEXT PRIMARY KEY, session TEXT NOT NULL, mode TEXT NOT NULL, symbol TEXT NOT NULL, side TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL,
  made REAL NOT NULL, expires REAL NOT NULL, body TEXT NOT NULL, seal TEXT NOT NULL, approved_seal TEXT, decided REAL, sent REAL, tag TEXT, order_id TEXT, done REAL, filled REAL NOT NULL DEFAULT 0,
  fill REAL, note TEXT NOT NULL DEFAULT '', UNIQUE(session, mode, symbol, side));
CREATE TABLE IF NOT EXISTS auto_log(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, plan TEXT, event TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS auto_log_fixed BEFORE UPDATE ON auto_log BEGIN SELECT RAISE(ABORT, 'The automation log cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS auto_log_kept BEFORE DELETE ON auto_log BEGIN SELECT RAISE(ABORT, 'The automation log cannot be changed'); END;
CREATE TABLE IF NOT EXISTS bell(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, tone TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
"""

# Columns added after the first release. Older files get them on opening, empty.
ADDED = {"positions": {"plan": "TEXT", "trail": "INTEGER NOT NULL DEFAULT 0", "first_stop": "REAL", "best": "REAL", "hit": "REAL",
                       "closing": "INTEGER NOT NULL DEFAULT 0", "judged": "REAL"},  # a trailing stop: on or off, the stop it began with, the best price since. `hit`: when it reached its target early and was held on
         "orders": {"plan": "TEXT", "short": "INTEGER NOT NULL DEFAULT 0", "trail": "INTEGER NOT NULL DEFAULT 0", "closing": "INTEGER NOT NULL DEFAULT 0"},  # `closing`: the stop counts only at the closing price. `judged`: the last close it was compared with
         # The mood a promise or signal was made in, as a range of analysis/ranges.py. `kept` is what the bot said in the other mood
         "promises": {"view": "TEXT NOT NULL DEFAULT '6M'"}, "bot_watch": {"view": "TEXT NOT NULL DEFAULT '6M'", "kept": "TEXT"}, "bot_log": {"view": "TEXT NOT NULL DEFAULT '6M'", "gain": "REAL", "short": "INTEGER NOT NULL DEFAULT 0"}}

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
refresh_from = 0.0  # Fetch Market sets this: market lists saved earlier count as expired


def _connection() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(data_dir() / "skymoney.db", check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        for table, columns in ADDED.items():
            have = {r["name"] for r in _conn.execute(f"PRAGMA table_info({table})")}
            for name, kind in columns.items():
                if name not in have:
                    _conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    return _conn


@contextmanager
def tx():
    """All-or-nothing write, serialised across threads."""
    with _lock:
        c = _connection()
        if c.in_transaction:  # nested call joins the outer transaction
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise


def rows(sql: str, args=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in _connection().execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    found = rows(sql, args)
    return found[0] if found else None


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def cache_get(key: str, max_age: float):
    row = one("SELECT at, body FROM cache WHERE key=?", (key,))
    return json.loads(row["body"]) if row and time.time() - row["at"] <= max_age else None


def limit(seconds: float) -> float:
    """How old a saved market list may be, allowing for a Fetch Market request."""
    return min(seconds, time.time() - refresh_from)


def cache_put(key: str, value) -> None:
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, time.time(), json.dumps(value).encode()))


def hist_put(symbol: str, days: np.ndarray, ohlcv: np.ndarray) -> None:
    buf = io.BytesIO()
    np.savez_compressed(buf, d=days.astype("int32"), x=ohlcv.astype("float64"))
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO hist VALUES(?,?,?)", (symbol, time.time(), buf.getvalue()))


def hist_get(symbol: str, newer_than: float):
    row = one("SELECT at, body FROM hist WHERE symbol=?", (symbol,))
    if not row or row["at"] < newer_than:
        return None
    with np.load(io.BytesIO(row["body"]), allow_pickle=False) as z:
        return z["d"], z["x"]


def log_live(event: str, detail: dict) -> None:
    with tx() as c:
        c.execute("INSERT INTO live_log(at,event,detail) VALUES(?,?,?)", (time.time(), event, json.dumps(detail)))

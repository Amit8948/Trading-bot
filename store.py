"""SQLite persistence: trades, equity snapshots, and engine settings.

Single-file DB (trading.db) so the whole thing is portable to any server.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager

DB_PATH = "trading.db"
_lock = threading.Lock()


@contextmanager
def _conn():
    # check_same_thread=False because the engine runs in a background thread.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        with _lock:
            yield conn
            conn.commit()
    finally:
        conn.close()


def init():
    with _conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT, mode TEXT, symbol TEXT, side TEXT, qty INTEGER,
                entry REAL, exit REAL, stop REAL, target REAL,
                gross REAL, cost REAL, net REAL, status TEXT, reason TEXT,
                broker_order_id TEXT
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, msg TEXT
            )"""
        )


# ---- settings (key/value JSON) ----
def get_setting(key: str, default=None):
    with _conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default


def set_setting(key: str, value):
    with _conn() as c:
        c.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


# ---- trades ----
def insert_open_trade(t: dict) -> int:
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO trades(ts,mode,symbol,side,qty,entry,stop,target,status,broker_order_id)
               VALUES(?,?,?,?,?,?,?,?, 'OPEN', ?)""",
            (t["ts"], t["mode"], t["symbol"], t["side"], t["qty"],
             t["entry"], t["stop"], t["target"], t.get("broker_order_id")),
        )
        return cur.lastrowid


def close_trade(trade_id: int, exit_px: float, gross: float, cost: float,
                net: float, reason: str):
    with _conn() as c:
        c.execute(
            """UPDATE trades SET exit=?, gross=?, cost=?, net=?, status='CLOSED', reason=?
               WHERE id=?""",
            (exit_px, gross, cost, net, reason, trade_id),
        )


def open_trades() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM trades WHERE status='OPEN'").fetchall()
        return [dict(r) for r in rows]


def recent_trades(limit: int = 100) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def todays_net(today_str: str) -> float:
    with _conn() as c:
        row = c.execute(
            "SELECT COALESCE(SUM(net),0) AS s FROM trades "
            "WHERE status='CLOSED' AND substr(ts,1,10)=?",
            (today_str,),
        ).fetchone()
        return float(row["s"])


def todays_trade_count(today_str: str) -> int:
    with _conn() as c:
        row = c.execute(
            "SELECT COUNT(*) AS n FROM trades WHERE substr(ts,1,10)=?", (today_str,)
        ).fetchone()
        return int(row["n"])


def total_net() -> float:
    with _conn() as c:
        row = c.execute(
            "SELECT COALESCE(SUM(net),0) AS s FROM trades WHERE status='CLOSED'"
        ).fetchone()
        return float(row["s"])


# ---- log ----
def add_log(ts: str, level: str, msg: str):
    with _conn() as c:
        c.execute("INSERT INTO log(ts,level,msg) VALUES(?,?,?)", (ts, level, msg))


def recent_logs(limit: int = 50) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

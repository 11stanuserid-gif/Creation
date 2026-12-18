"""db.py — ek hi SQLite file me settings + accounts + runs.

Settings: key/value table (admin panel se edit hota hai, restart pe bacha rehta hai)
Accounts: bane hue accounts + session file path
Runs:     har bulk run ka record (progress bot/panel me dikhane ke liye)
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

DATA_DIR = Path(os.getenv("APP_DATA_DIR", "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.getenv("APP_DB", str(DATA_DIR / "app.db")))

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    email       TEXT,
    password    TEXT,
    status      TEXT NOT NULL DEFAULT 'active',
    session_path TEXT,
    proxy       TEXT,
    note        TEXT,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    total       INTEGER NOT NULL DEFAULT 0,
    ok          INTEGER NOT NULL DEFAULT 0,
    failed      INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'running',
    log_path    TEXT,
    started_at  REAL NOT NULL,
    finished_at REAL
);

CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    level   TEXT,
    source  TEXT,
    message TEXT
);
"""

_LOCK = threading.Lock()
_CONN: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _CONN
    with _LOCK:
        if _CONN is None:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            _CONN = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
            _CONN.row_factory = sqlite3.Row
            _CONN.execute("PRAGMA journal_mode=WAL")
            _CONN.executescript(SCHEMA)
            _CONN.commit()
        return _CONN


# --------------------------------------------------------------------- settings
def sget(key: str, default: str = "") -> str:
    r = conn().execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return default if r is None else r["v"]


def sset(key: str, value: str) -> None:
    c = conn()
    c.execute(
        "INSERT INTO settings (k, v, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at",
        (key, value, time.time()),
    )
    c.commit()


def sget_bool(key: str, default: bool = False) -> bool:
    v = sget(key, "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


def sget_int(key: str, default: int = 0) -> int:
    try:
        return int(float(sget(key, str(default)) or default))
    except Exception:  # noqa: BLE001
        return default


def all_settings() -> dict[str, str]:
    return {r["k"]: r["v"] for r in conn().execute("SELECT k, v FROM settings")}


def need_setup() -> bool:
    """Bot token + admin id dono hone chahiye, warna setup maango."""
    return not sget("bot_token") or not sget("admin_ids").strip()


# --------------------------------------------------------------------- accounts
def add_account(email: str, password: str = "", session_path: str = "",
                proxy: str = "", status: str = "active", note: str = "") -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO accounts (email,password,status,session_path,proxy,note,created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (email, password, status, session_path, proxy, note, time.time()),
    )
    c.commit()
    return int(cur.lastrowid)


def list_accounts(limit: int = 200) -> list[dict]:
    rows = conn().execute(
        "SELECT * FROM accounts ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def accounts_count() -> int:
    return int(conn().execute("SELECT COUNT(*) c FROM accounts").fetchone()["c"])


def mark_account(acc_id: int, status: str, note: str = "") -> None:
    c = conn()
    c.execute("UPDATE accounts SET status=?, note=? WHERE id=?", (status, note, acc_id))
    c.commit()


# ------------------------------------------------------------------------- runs
def start_run(total: int, log_path: str) -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO runs (total,status,log_path,started_at) VALUES (?,?,?,?)",
        (total, "running", log_path, time.time()),
    )
    c.commit()
    return int(cur.lastrowid)


def update_run(run_id: int, **kw) -> None:
    if not kw:
        return
    cols = ", ".join(f"{k}=?" for k in kw)
    c = conn()
    c.execute(f"UPDATE runs SET {cols} WHERE id=?", (*kw.values(), run_id))
    c.commit()


def finish_run(run_id: int, status: str) -> None:
    c = conn()
    c.execute(
        "UPDATE runs SET status=?, finished_at=? WHERE id=?", (status, time.time(), run_id)
    )
    c.commit()


def get_run(run_id: int) -> dict | None:
    r = conn().execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return dict(r) if r else None


def last_run() -> dict | None:
    r = conn().execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def bump_run(run_id: int, ok: int = 0, failed: int = 0) -> None:
    c = conn()
    c.execute("UPDATE runs SET ok=ok+?, failed=failed+? WHERE id=?", (ok, failed, run_id))
    c.commit()


# ----------------------------------------------------------------------- events
def event(level: str, source: str, message: str) -> None:
    c = conn()
    c.execute(
        "INSERT INTO events (ts,level,source,message) VALUES (?,?,?,?)",
        (time.time(), level, source, message[:2000]),
    )
    c.commit()


def recent_events(limit: int = 100) -> list[dict]:
    rows = conn().execute(
        "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    c = conn()
    total = int(c.execute("SELECT COUNT(*) c FROM accounts").fetchone()["c"])
    active = int(
        c.execute("SELECT COUNT(*) c FROM accounts WHERE status='active'").fetchone()["c"]
    )
    bad = int(
        c.execute("SELECT COUNT(*) c FROM accounts WHERE status!='active'").fetchone()["c"]
    )
    return {"total": total, "active": active, "inactive": bad}


def dump_json(path: str) -> None:
    Path(path).write_text(
        json.dumps({"accounts": list_accounts(10000)}, indent=2), encoding="utf-8"
    )

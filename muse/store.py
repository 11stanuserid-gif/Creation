"""SQLite job store — resume, checkpoint, stats.

Har account ek row hai. Script crash ho jaye ya band karo — dobara chalane pe
wahi se uthayega jahan chhoda tha (status='pending' wale).

  python run.py --status      # kya kya pending hai
  python run.py --resume      # bache hue accounts banao
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    email       TEXT UNIQUE,
    password    TEXT,
    proxy       TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    step        TEXT NOT NULL DEFAULT 'new',
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    storage     TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id   INTEGER,
    ts       REAL NOT NULL,
    level    TEXT,
    step     TEXT,
    message  TEXT
);
"""

PENDING = "pending"
RUNNING = "running"
DONE = "done"
FAILED = "failed"


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()

    # --------------------------------------------------------- enqueue
    def enqueue(self, n: int, prefix: str = "") -> int:
        """n naye pending jobs. Already utne pending ho to skip."""
        pending = self.count(PENDING)
        need = max(0, n - pending)
        now = time.time()
        for _ in range(need):
            self.db.execute(
                "INSERT INTO jobs (status, step, created_at, updated_at) "
                "VALUES (?, 'new', ?, ?)",
                (PENDING, now, now),
            )
        self.db.commit()
        return need

    def set_email(self, job_id: int, email: str, password: str,
                  proxy: str = "", storage: str = "") -> None:
        self.db.execute(
            "UPDATE jobs SET email=?, password=?, proxy=?, storage=?, updated_at=? "
            "WHERE id=?",
            (email, password, proxy, storage, time.time(), job_id),
        )
        self.db.commit()

    # ----------------------------------------------------------- claim
    def claim_next(self) -> sqlite3.Row | None:
        cur = self.db.execute(
            "SELECT * FROM jobs WHERE status=? ORDER BY id LIMIT 1", (PENDING,)
        )
        row = cur.fetchone()
        if not row:
            return None
        self.db.execute(
            "UPDATE jobs SET status=?, updated_at=? WHERE id=?",
            (RUNNING, time.time(), row["id"]),
        )
        self.db.commit()
        return self.get(row["id"])

    def get(self, job_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    def step(self, job_id: int, step: str) -> None:
        self.db.execute(
            "UPDATE jobs SET step=?, updated_at=? WHERE id=?",
            (step, time.time(), job_id),
        )
        self.db.commit()

    # ---------------------------------------------------------- finish
    def done(self, job_id: int, storage: str = "") -> None:
        self.db.execute(
            "UPDATE jobs SET status=?, step='done', storage=?, updated_at=? WHERE id=?",
            (DONE, storage, time.time(), job_id),
        )
        self.db.commit()

    def fail(self, job_id: int, error: str, retry: bool = False) -> None:
        status = PENDING if retry else FAILED
        self.db.execute(
            "UPDATE jobs SET status=?, error=?, attempts=attempts+1, updated_at=? "
            "WHERE id=?",
            (status, error[:800], time.time(), job_id),
        )
        self.db.commit()

    def requeue_running(self) -> int:
        """Crash ke baad atke hue 'running' jobs wapas pending karo."""
        cur = self.db.execute(
            "UPDATE jobs SET status=? WHERE status=?", (PENDING, RUNNING)
        )
        self.db.commit()
        return cur.rowcount

    # ------------------------------------------------------------ stats
    def count(self, status: str | None = None) -> int:
        if status is None:
            q = "SELECT COUNT(*) c FROM jobs"
            return self.db.execute(q).fetchone()["c"]
        return self.db.execute(
            "SELECT COUNT(*) c FROM jobs WHERE status=?", (status,)
        ).fetchone()["c"]

    def stats(self) -> dict:
        rows = self.db.execute(
            "SELECT status, COUNT(*) c FROM jobs GROUP BY status"
        ).fetchall()
        d = {r["status"]: r["c"] for r in rows}
        d["total"] = sum(d.values())
        return d

    def accounts(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM jobs WHERE status=? AND storage IS NOT NULL AND storage<>'' "
            "ORDER BY id", (DONE,)
        ).fetchall()

    def log_event(self, job_id: int | None, level: str, step: str, msg: str) -> None:
        self.db.execute(
            "INSERT INTO events (job_id, ts, level, step, message) VALUES (?,?,?,?,?)",
            (job_id, time.time(), level, step, msg[:2000]),
        )
        self.db.commit()

    def export(self, path: str | Path) -> Path:
        p = Path(path)
        rows = [dict(r) for r in self.db.execute("SELECT * FROM jobs").fetchall()]
        p.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        return p

    def close(self) -> None:
        try:
            self.db.close()
        except Exception:  # noqa: BLE001
            pass

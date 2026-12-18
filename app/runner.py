"""runner.py — engine subprocess ka manager.

Bot aur panel dono yahi use karte hain:
  runner.start(5)   -> background me accounts banana shuru
  runner.stop()     -> graceful stop (STOP flag + process group kill)
  runner.status()   -> {running, run_id, ok, failed, total, log}
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import db

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
STOP_FILE = db.DATA_DIR / "STOP"

_proc: subprocess.Popen | None = None
_reader: threading.Thread | None = None
_lock = threading.Lock()


def is_running() -> bool:
    return _proc is not None and _proc.poll() is None


def _cmd(n: int, run_id: int) -> list[str]:
    py = sys.executable or "python3"
    base = [py, "-m", "app.engine", "--n", str(n), "--run-id", str(run_id)]
    # server pe display nahi hota -> xvfb me chalao (headful chromium ke liye)
    if not os.getenv("DISPLAY") and shutil.which("xvfb-run"):
        return ["xvfb-run", "-a", *base]
    return base


def _pump(proc: subprocess.Popen, run_id: int, log_path: Path) -> None:
    assert proc.stdout is not None
    with open(log_path, "a", encoding="utf-8", buffering=1) as lf:
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            lf.write(line + "\n")
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            kind = ev.get("event")
            if kind == "account":
                db.event("info" if ev.get("ok") else "warn", "engine",
                         f"{ev.get('email','')}: "
                         f"{'OK' if ev.get('ok') else ev.get('error') or ev.get('state') or 'fail'}")
            elif kind == "stop":
                db.event("warn", "engine", f"stopped: {ev.get('reason')}")
    code = proc.wait()
    status = "done" if code == 0 else ("stopped" if code in (143, -15, 130) else "failed")
    db.finish_run(run_id, status)
    db.event("info", "runner", f"run #{run_id} finished → {status} (exit {code})")


def start(n: int) -> tuple[bool, str]:
    """Bulk run shuru karo. (ok, message)"""
    global _proc, _reader
    with _lock:
        if is_running():
            return False, "Ek run pehle se chal raha hai — pehle stop karo."
        if STOP_FILE.exists():
            STOP_FILE.unlink()

        log_path = LOG_DIR / f"run_{time.strftime('%Y%m%d_%H%M%S')}.log"
        run_id = db.start_run(n, str(log_path))
        proc = subprocess.Popen(
            _cmd(n, run_id),
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            preexec_fn=os.setsid if os.name == "posix" else None,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        _proc = proc
        _reader = threading.Thread(target=_pump, args=(proc, run_id, log_path), daemon=True)
        _reader.start()
        db.event("info", "runner", f"run #{run_id} started ({n} accounts)")
        return True, f"Run #{run_id} shuru — {n} accounts. Log: {log_path.name}"


def stop(force: bool = False) -> str:
    global _proc
    if not is_running():
        return "Koi run chal nahi raha."
    STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STOP_FILE.write_text("1")
    assert _proc is not None
    time.sleep(1.0 if not force else 0.0)
    if is_running() and force:
        try:
            os.killpg(os.getpgid(_proc.pid), signal.SIGTERM)
        except Exception:  # noqa: BLE001
            try:
                _proc.terminate()
            except Exception:  # noqa: BLE001
                pass
    return "Stop signal bhej diya — current account ke baad ruk jayega."


def status() -> dict:
    run = db.last_run() or {}
    running = is_running()
    log_path = run.get("log_path") or ""
    return {
        "running": running,
        "run_id": run.get("id"),
        "total": run.get("total", 0),
        "ok": run.get("ok", 0),
        "failed": run.get("failed", 0),
        "status": "running" if running else run.get("status", "idle"),
        "log": Path(log_path).name if log_path else "",
        "log_path": log_path,
    }


def tail(n: int = 60) -> str:
    logs = sorted(LOG_DIR.glob("run_*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return "(abhi koi log nahi)"
    lines = logs[-1].read_text(errors="replace").splitlines()
    return "\n".join(lines[-n:])


def clean_stop_flag() -> None:
    if STOP_FILE.exists():
        try:
            STOP_FILE.unlink()
        except Exception:  # noqa: BLE001
            pass

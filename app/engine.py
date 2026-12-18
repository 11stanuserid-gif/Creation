"""engine.py — bulk signup runner (alag process me chalta hai).

Kyun alag process: playwright crash ho jaye ya browser hang ho jaye to
bot/panel zinda rahe, aur stop karna easy ho (process band karo).

Usage:
  python -m app.engine --n 5 --run-id 12

Har account ka result JSON line me stdout pe aata hai (runner usko padhta hai).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import db, settings  # noqa: E402


def emit(**kw) -> None:
    kw.setdefault("ts", time.time())
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def stop_requested() -> bool:
    return (db.DATA_DIR / "STOP").exists()


async def run(n: int, run_id: int) -> int:
    from muse import logger as _logger
    from muse.browser import BrowserFactory
    from muse.captcha import CaptchaSolver
    from muse.flow import signup_once
    from muse.mailer import build as build_mailer
    from muse.proxies import ProxyPool

    cfg = settings.build_muse_cfg()
    _logger.setup("INFO", ROOT / "logs")

    total = max(1, n)
    ok = 0
    failed = 0
    consecutive_fail = 0

    mailer = build_mailer(cfg)
    pool = ProxyPool(cfg)
    solver = CaptchaSolver(cfg) if cfg.get("captcha", {}).get("enabled") else None
    factory = BrowserFactory(cfg)
    await factory.start()

    emit(event="start", run_id=run_id, total=total, provider=cfg.get("email", {}).get("provider"))

    try:
        for i in range(1, total + 1):
            if stop_requested():
                emit(event="stop", reason="requested", done=i - 1)
                break

            emit(event="progress", index=i, total=total, phase="new_account")

            proxy_url = ""
            try:
                px = await pool.acquire(f"acc{i}")
                proxy_url = px.url if px else ""
            except Exception as e:  # noqa: BLE001
                emit(event="warn", message=f"proxy acquire fail: {e}")

            try:
                made = mailer.new_address()
                email = await made if asyncio.iscoroutine(made) else made
            except Exception as e:  # noqa: BLE001
                emit(event="account", ok=False, email="", error=f"mail setup: {e}")
                failed += 1
                db.bump_run(run_id, failed=1)
                continue

            emit(event="progress", index=i, total=total, phase="signup", email=email)

            try:
                res = await signup_once(
                    cfg, factory, mailer, email=email,
                    max_attempts=cfg.get("run", {}).get("confirm_attempts", 4),
                    cooldown=cfg.get("run", {}).get("cooldown_on_429", 180),
                    shot_prefix=f"screens/run{run_id}_{i}",
                    proxy_url=proxy_url,
                )
            except Exception as e:  # noqa: BLE001
                emit(event="account", ok=False, email=email, error=str(e)[:300])
                failed += 1
                db.bump_run(run_id, failed=1)
                consecutive_fail += 1
                if consecutive_fail >= 3:
                    emit(event="stop", reason="3 consecutive fails")
                    break
                continue

            if res.ok:
                ok += 1
                consecutive_fail = 0
                acc_id = db.add_account(
                    email=res.email or email, password="",
                    session_path=res.state if res.state and res.state not in
                    ("NAV_FAIL", "AGE_CHECK", "HUMAN_CHECK") else "",
                    proxy=proxy_url.split("@")[-1] if proxy_url else "",
                    status="active", note=res.note or "",
                )
                db.bump_run(run_id, ok=1)
                emit(event="account", ok=True, id=acc_id, email=res.email or email,
                     session=res.state, attempts=res.attempts)
            else:
                failed += 1
                consecutive_fail += 1
                db.bump_run(run_id, failed=1)
                emit(event="account", ok=False, email=res.email or email,
                     state=res.state, note=res.note, attempts=res.attempts)
                if consecutive_fail >= 3:
                    emit(event="stop", reason="3 consecutive fails")
                    break

            if i < total and not stop_requested():
                lo = int(cfg.get("run", {}).get("stagger_min", 60))
                hi = max(lo, int(cfg.get("run", {}).get("stagger_max", 120)))
                wait = lo + (hash(str(time.time())) % max(1, hi - lo))
                emit(event="progress", phase="stagger", seconds=wait, index=i, total=total)
                for _ in range(wait):
                    if stop_requested():
                        break
                    await asyncio.sleep(1)
    finally:
        try:
            await factory.stop()
        except Exception:  # noqa: BLE001
            pass

    emit(event="done", run_id=run_id, ok=ok, failed=failed, total=total)
    return 0 if ok else 5


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1)
    ap.add_argument("--run-id", type=int, default=0)
    args = ap.parse_args()

    # purana stop flag hata do
    stop_file = db.DATA_DIR / "STOP"
    if stop_file.exists():
        stop_file.unlink()

    try:
        return asyncio.run(run(args.n, args.run_id))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

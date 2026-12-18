#!/usr/bin/env python3
"""create_one.py — ek muse.ai account end-to-end banao (live).

429 rate limit aaye to flow khud cooldown + resend + retry karta hai.

Usage:
  xvfb-run -a .venv/bin/python scripts/create_one.py                       # guerrilla
  xvfb-run -a .venv/bin/python scripts/create_one.py --provider tempmail   # mail.tm
  xvfb-run -a .venv/bin/python scripts/create_one.py --domain pokemail.net
  xvfb-run -a .venv/bin/python scripts/create_one.py --max 3 --cooldown 240
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from muse.browser import BrowserFactory        # noqa: E402
from muse.config import Config                 # noqa: E402
from muse.flow import signup_once              # noqa: E402
from muse.mailer import build as build_mailer  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", default="")
    ap.add_argument("--provider", default="guerrilla")
    ap.add_argument("--domain", default="")
    ap.add_argument("--max", type=int, default=4, help="confirm attempts")
    ap.add_argument("--cooldown", type=int, default=180, help="429 ke baad wait (s)")
    ap.add_argument("--wait", type=int, default=150, help="mail wait (s)")
    ap.add_argument("--shot-prefix", default="screens/one")
    ap.add_argument("--proxy", default="", help="upstream proxy (chain ho ke jayega)")
    args = ap.parse_args()

    cfg = Config.load()
    from muse import logger as _lg
    _lg.setup(str(cfg.get('logging', {}).get('level', 'INFO')), ROOT / 'logs')
    cfg._data.setdefault("browser", {})["mode"] = (
        "cdp" if cfg.get("browser", {}).get("cdp_url") else "local")
    cfg._data["browser"]["headless"] = False
    em = cfg._data.setdefault("email", {})
    em["provider"] = args.provider
    em["wait_timeout"] = args.wait
    em["poll_every"] = 4
    if args.domain:
        em["guerrilla_domain"] = args.domain

    mailer = build_mailer(cfg)
    email = args.email
    if not email:
        made = mailer.new_address()
        email = await made if asyncio.iscoroutine(made) else made
    print(f"[cfg] provider={em['provider']} domain={em.get('guerrilla_domain','')}", flush=True)
    print(f"[acct] {email}", flush=True)

    factory = BrowserFactory(cfg)
    await factory.start()
    try:
        res = await signup_once(cfg, factory, mailer, email=email,
                                max_attempts=args.max, cooldown=args.cooldown,
                                shot_prefix=args.shot_prefix,
                                proxy_url=args.proxy)
    finally:
        await factory.stop()

    print(f"[result] ok={res.ok} attempts={res.attempts} "
          f"429s={res.rate_limited} code={res.code}", flush=True)
    if res.note:
        print(f"[note] {res.note}", flush=True)
    if res.state:
        print(f"[saved] {res.state}", flush=True)
    print("[json]", json.dumps({
        "email": res.email, "ok": res.ok, "code": res.code,
        "state": res.state, "attempts": res.attempts,
        "rate_limited": res.rate_limited, "note": res.note,
    }, ensure_ascii=False), flush=True)
    return 0 if res.ok else 5


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

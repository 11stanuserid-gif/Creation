"""wizard.py — terminal first-run wizard.

Docker/VPS pe TTY ho to deploy hote hi ye sawaal poochhega.
Cloud (Render/Railway) pe TTY nahi hota — wahan web /setup page kaam karta hai.
"""

from __future__ import annotations

import getpass
import os
import sys

from . import db, settings


def _ask(text: str, default: str = "") -> str:
    prompt = f"{text}" + (f" [{default}]" if default else "") + ": "
    try:
        val = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return default
    return val or default


def run() -> None:
    print("\n" + "=" * 58)
    print("  Zaka Muse Deploy — pehli baar setup")
    print("=" * 58)
    print(" Bot token @BotFather se milega (/newbot). Admin ID @userinfobot se.\n")

    token = _ask("Telegram bot token")
    while not token:
        print(" token zaroori hai.")
        token = _ask("Telegram bot token")

    ids: list[str] = []
    while not ids:
        raw = _ask("Admin Telegram IDs (comma se alag)")
        parts = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
        ids = [p for p in parts if p.lstrip("-").isdigit()]
        if not ids:
            print(" numeric ID daalo, jaise 123456789")

    pw = ""
    while not pw:
        pw = getpass.getpass(" Admin panel password (khaali = auto-generate): ").strip()
        if not pw:
            import secrets

            pw = secrets.token_urlsafe(9)
            print(f" auto-generated: {pw}")
            break

    settings.set_many({
        "bot_token": token,
        "admin_ids": ",".join(ids),
        "panel_password": pw,
        "public_url": _ask("Public URL (optional, e.g. https://xxx.onrender.com)"),
    })
    db.event("info", "wizard", "terminal setup complete")
    print("\n✅ Setup ho gaya. Panel password: " + pw)
    print("   Settings baad me web panel se change kar sakte ho.\n")
    if not sys.stdin.isatty():
        return


def can_run() -> bool:
    return sys.stdin.isatty() and os.getenv("NO_WIZARD", "") not in ("1", "true")

"""main.py — ek hi process me: web panel + telegram bot + engine launcher.

  python -m app.main

Pehli baar:
  • TTY hai (docker run -it / VPS ssh)  -> terminal wizard sawaal poochhega
  • TTY nahi (Render/Railway/cloud)     -> http://host:PORT/setup page khulega
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys

import uvicorn

from . import db, settings, wizard

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")


def banner(port: int) -> None:
    shown = settings.get("public_url") or f"http://localhost:{port}"
    setup_needed = db.need_setup()
    print("\n" + "─" * 60)
    print("  Zaka Muse Deploy — running")
    print("─" * 60)
    print(f"  Panel      : {shown}")
    print(f"  Password   : {settings.get('panel_password')}")
    print(f"  Bot token  : {'✅ set' if settings.get('bot_token') else '❌ missing (panel me daalo)'}")
    print(f"  Admin IDs  : {settings.get('admin_ids') or '—'}")
    print(f"  Accounts   : {db.stats()['total']}")
    if setup_needed:
        print("─" * 60)
        print(f"  👉 SETUP: {shown}/setup kholo — bot token + admin ID + password")
        print("     (panel password upar wala use karo, ya naya set karo)")
    print("─" * 60 + "\n")


async def serve(port: int) -> None:
    from . import bot, panel

    stop_event = asyncio.Event()
    bot_task = asyncio.create_task(bot.run_polling(stop_event))

    config = uvicorn.Config(panel.app, host="0.0.0.0", port=port, log_level="warning")
    server = uvicorn.Server(config)

    try:
        await server.serve()
    finally:
        stop_event.set()
        bot_task.cancel()
        with contextlib.suppress(Exception):
            await bot_task


def main() -> int:
    db.conn()
    settings.seed_from_env()

    if db.need_setup() and wizard.can_run():
        wizard.run()

    port = int(os.getenv("PORT", "8000"))
    banner(port)
    try:
        asyncio.run(serve(port))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())

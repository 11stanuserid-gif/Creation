#!/usr/bin/env python3
"""Saved sessions ko verify karo — kaun abhi bhi zinda hai.

  python scripts/check_accounts.py                 # sab
  python scripts/check_accounts.py --limit 20
  python scripts/check_accounts.py --concurrency 3
  python scripts/check_accounts.py --prune           # dead sessions delete karo

Output:
  accounts/dead.txt   -> dead account names
  accounts/alive.txt  -> alive account names
  data/health.json    -> detail (ip, latency, status)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import async_playwright  # noqa: E402

from muse import logger  # noqa: E402
from muse.config import load as load_cfg  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ACC_DIR = ROOT / "accounts"
log = logger.get("check")


async def check_one(pw, state_file: Path, cfg, proxy_url: str = "") -> dict:
    t0 = time.time()
    browser = None
    ctx = None
    result = {"account": state_file.stem, "alive": None, "url": "", "error": ""}
    try:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        kw = {"storage_state": str(state_file)}
        if proxy_url:
            from muse.proxies import ProxyPool

            kw["proxy"] = ProxyPool.parse(proxy_url)

        ctx = await browser.new_context(**kw)
        page = await ctx.new_page()
        await page.goto(cfg.get("target", {}).get("url", "https://muse.ai/"),
                        wait_until="domcontentloaded", timeout=45_000)
        await asyncio.sleep(3)

        body = (await page.evaluate(
            "() => document.body ? document.body.innerText.toLowerCase() : ''"))[:8000]
        url = page.url
        result["url"] = url

        alive_markers = ["sign out", "log out", "logout", "dashboard",
                         "my library", "settings", "account"]
        dead_markers = ["log in", "sign in", "sign up", "get started"]

        if any(m in body for m in alive_markers):
            result["alive"] = True
        elif any(m in body for m in dead_markers):
            result["alive"] = False
        else:
            result["alive"] = None  # ambiguous

    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
        result["alive"] = None
    finally:
        result["ms"] = int((time.time() - t0) * 1000)
        try:
            if ctx:
                await ctx.close()
            if browser:
                await browser.close()
        except Exception:  # noqa: BLE001
            pass
    return result


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--config", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--prune", action="store_true", help="dead sessions delete")
    ap.add_argument("--proxy", default="", help="sab ke liye ek proxy")
    args = ap.parse_args()

    cfg = load_cfg(args.config)
    logger.setup(cfg.get("logging", {}).get("level", "INFO"),
                 cfg.get("logging", {}).get("dir", "logs"))

    files = sorted(ACC_DIR.glob("*.json"))
    if args.limit:
        files = files[: args.limit]
    if not files:
        log.error("koi session nahi mila: %s", ACC_DIR)
        return 1

    log.info("%s sessions check kar raha hoon (concurrency=%s)",
             len(files), args.concurrency)

    sem = asyncio.Semaphore(args.concurrency)
    results: list[dict] = []

    async with async_playwright() as pw:
        async def worker(f: Path) -> None:
            async with sem:
                r = await check_one(pw, f, cfg, args.proxy)
                results.append(r)
                mark = "OK  " if r["alive"] else ("DEAD" if r["alive"] is False else "??  ")
                log.info("%s %-28s %sms %s", mark, r["account"], r["ms"], r["error"])

        await asyncio.gather(*(worker(f) for f in files))

    alive = [r["account"] for r in results if r["alive"] is True]
    dead = [r["account"] for r in results if r["alive"] is False]
    unknown = [r["account"] for r in results if r["alive"] is None]

    ACC_DIR.mkdir(exist_ok=True)
    (ACC_DIR / "alive.txt").write_text("\n".join(alive) + "\n", encoding="utf-8")
    (ACC_DIR / "dead.txt").write_text("\n".join(dead) + "\n", encoding="utf-8")

    out = ROOT / "data" / "health.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    log.info("=" * 50)
    log.info("total=%s  alive=%s  dead=%s  unknown=%s",
             len(results), len(alive), len(dead), len(unknown))
    log.info("dead list → %s", ACC_DIR / "dead.txt")
    log.info("detail    → %s", out)

    if args.prune and dead:
        for name in dead:
            f = ACC_DIR / f"{name}.json"
            if f.exists():
                f.unlink()
                log.info("pruned %s", f.name)

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

"""Registration worker — state machine with retries + checkpoints.

Flow:
  PROXY → BROWSER → NAVIGATE → SIGNUP_FORM → FILL → CAPTCHA → SUBMIT
        → CONFIRM_PAGE → EMAIL_CODE → VERIFIED → SAVED

Har step pe DB me checkpoint hota hai. Fail pe screenshot + HTML save,
phir retry (naya proxy, naya browser).
"""

from __future__ import annotations

import asyncio
import random
import string
import time
from pathlib import Path

from . import logger, selectors as S
from .browser import BrowserFactory, Session
from .captcha import CaptchaError, CaptchaSolver
from .human import Human
from .mailer import Otp, build as build_mailer
from .proxies import ProxyPool
from .store import Store

log = logger.get("worker")

PASSWORD_ALPHABET_FALLBACK = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%"


class AccountFailed(Exception):
    """Permanent fail — retry se fayda nahi (email already used, etc.)."""


class RegistrationWorker:
    def __init__(self, cfg, store: Store, factory: BrowserFactory,
                 pool: ProxyPool, solver: CaptchaSolver) -> None:
        self.cfg = cfg
        self.store = store
        self.factory = factory
        self.pool = pool
        self.solver = solver
        self.mailer = build_mailer(cfg)
        self.human = Human(cfg)
        self.sel = cfg.get("selectors", {})
        self.run_cfg = cfg.get("run", {})
        self.screens_dir = cfg.path("screens")
        self.dry_run = bool(self.run_cfg.get("dry_run", False))
        self.sel_cfg = self.cfg.get("selectors", {})

    # ------------------------------------------------------------ util
    def _password(self) -> str:
        p = self.cfg.get("password", {})
        n = int(p.get("length", 16))
        alpha = p.get("alphabet") or PASSWORD_ALPHABET_FALLBACK
        while True:
            pw = "".join(random.choices(alpha, k=n))
            if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                    and any(c.isdigit() for c in pw)):
                return pw

    def _sel(self, key: str):
        return self.sel_cfg.get(key) or []

    async def _shot(self, page, tag: str) -> Path | None:
        if not self.cfg.get("logging", {}).get("screenshot_on_fail", True):
            return None
        try:
            ts = time.strftime("%H%M%S")
            p = self.screens_dir / f"{tag}_{ts}.png"
            await page.screenshot(path=str(p), full_page=True)
            log.info("screenshot → %s", p.name)
            return p
        except Exception as e:  # noqa: BLE001
            log.debug("screenshot fail: %s", e)
            return None

    async def _dump_html(self, page, tag: str) -> Path | None:
        if not self.cfg.get("logging", {}).get("keep_html_on_fail", True):
            return None
        try:
            p = self.screens_dir / f"{tag}_{time.strftime('%H%M%S')}.html"
            p.write_text(await page.content(), encoding="utf-8")
            return p
        except Exception:  # noqa: BLE001
            return None

    async def _toast(self, page) -> str:
        """Visible error message uthao."""
        for sel in self._sel("error_toast"):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=800):
                    txt = (await loc.inner_text()).strip()
                    if txt:
                        return txt[:300]
            except Exception:  # noqa: BLE001
                continue
        return ""

    # --------------------------------------------------------- success
    async def _is_logged_in(self, page) -> bool:
        cfg_t = self.cfg.get("target", {})
        url = page.url.lower()
        if any(u.lower() in url for u in (cfg_t.get("success_url_contains") or [])):
            return True
        try:
            body = (await page.evaluate(
                "() => document.body ? document.body.innerText.toLowerCase() : ''"))[:6000]
        except Exception:  # noqa: BLE001
            return False
        return any(t.lower() in body for t in (cfg_t.get("success_text_contains") or []))

    # ============================================================ main
    async def run_one(self, job) -> bool:
        """Ek job = ek account. Poora flow muse/flow.py me hai (429-aware)."""
        from .flow import signup_once

        job_id = job["id"]
        tag = f"job{job_id}"

        override = ""
        try:
            override = (self.cfg.get("browser", {}) or {}).get("proxy_override", "") or ""
        except Exception:  # noqa: BLE001
            override = ""

        run_cfg = self.cfg.get("run", {})
        max_proxy_tries = int(run_cfg.get("proxy_tries", 3))
        last_msg = "unknown fail"

        for ptry in range(1, max_proxy_tries + 1):
            proxy = None if override else await self.pool.acquire(tag)
            proxy_url = override or (proxy.url if proxy else "")
            if proxy:
                log.info("[%s] proxy → %s (try %s/%s)", tag, proxy, ptry, max_proxy_tries)

            email = self.mailer.new_address()
            if asyncio.iscoroutine(email):
                email = await email
            self.store.set_email(job_id, email, "", proxy_url)
            self.store.step(job_id, "signup")
            log.info("[%s] account → %s", tag, email)

            try:
                res = await signup_once(
                    self.cfg, self.factory, self.mailer, email=email,
                    max_attempts=int(run_cfg.get("confirm_attempts", 4)),
                    cooldown=int(run_cfg.get("cooldown_on_429", 180)),
                    shot_prefix=f"screens/{tag}",
                    proxy_url=proxy_url,
                    dry_run=bool(run_cfg.get("dry_run", False)),
                )
            except Exception as e:  # noqa: BLE001
                log.warning("[%s] run error: %s", tag, repr(e)[:160])
                res = None
                last_msg = f"error: {repr(e)[:120]}"

            if res and res.ok:
                self.store.done(job_id, storage=res.state)
                self.store.log_event(job_id, "INFO", "done",
                                     f"saved {Path(res.state).name if res.state else ''}")
                log.info("[%s] ✅ done (%s tries, %s x 429)", tag, res.attempts,
                         res.rate_limited)
                return True

            # ---- retry-able failures -> naya proxy
            if res is not None and res.state in ("NAV_FAIL", "AGE_CHECK"):
                last_msg = res.note or res.state
                if proxy is not None:
                    try:
                        proxy.bad += 3
                        proxy.alive = False
                    except Exception:  # noqa: BLE001
                        pass
                log.warning("[%s] %s — next proxy", tag, res.state)
                continue
            if res is None:
                if proxy is not None:
                    try:
                        proxy.bad += 3
                        proxy.alive = False
                    except Exception:  # noqa: BLE001
                        pass
                continue

            last_msg = res.note or "unknown fail"
            if res.rate_limited and res.attempts >= int(run_cfg.get("confirm_attempts", 4)):
                last_msg = f"rate limited ({res.rate_limited}x429) — proxy rotate karo"
            break

        self.store.log_event(job_id, "ERROR", "fail", last_msg)
        log.error("[%s] ❌ %s", tag, last_msg)
        raise AccountFailed(last_msg)

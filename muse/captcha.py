"""Captcha solver — 2captcha / capsolver / anti-captcha / yescaptcha.

Supports: hCaptcha, reCAPTCHA v2/v3, Cloudflare Turnstile.

Usage:
    solver = CaptchaSolver(cfg)
    kind, sitekey = await solver.detect(page)
    token = await solver.solve(kind, sitekey, page.url)
    await solver.inject(page, kind, token)
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from . import net

log = logging.getLogger("captcha")

# ------------------------------------------------------------------ detect
DETECT_JS = """
() => {
  const out = {kind: null, sitekey: null, iframe: null};

  const pick = (sel) => document.querySelector(sel);

  // Cloudflare Turnstile
  let el = pick('[data-sitekey]');
  if (el) {
    const key = el.getAttribute('data-sitekey');
    const cls = (el.className || '') + ' ' + (el.getAttribute('data-callback') || '');
    if (/turnstile|cf-/i.test(cls) || /challenges\\.cloudflare\\.com/.test(
          (pick('iframe[src*="challenges.cloudflare.com"]')||{}).src || '')) {
      out.kind = 'turnstile'; out.sitekey = key; return out;
    }
    if (/hcaptcha/i.test(cls) || /hcaptcha/i.test(el.outerHTML || '')) {
      out.kind = 'hcaptcha'; out.sitekey = key; return out;
    }
    if (/recaptcha/i.test(cls) || /g-recaptcha/.test(el.outerHTML || '')) {
      out.kind = 'recaptcha_v2'; out.sitekey = key; return out;
    }
  }

  // iframe se
  const frames = [...document.querySelectorAll('iframe')];
  for (const f of frames) {
    const s = f.src || '';
    const m = s.match(/[?&](?:k|sitekey|key)=([^&]+)/);
    if (/hcaptcha\\.com/.test(s))   { out.kind='hcaptcha';     out.sitekey = m ? decodeURIComponent(m[1]) : null; return out; }
    if (/recaptcha.*\\/anchor/.test(s)) { out.kind='recaptcha_v2'; out.sitekey = m ? decodeURIComponent(m[1]) : null; return out; }
    if (/challenges\\.cloudflare\\.com/.test(s)) { out.kind='turnstile'; out.sitekey = m ? decodeURIComponent(m[1]) : null; return out; }
  }

  // grecaptcha global
  if (window.grecaptcha && typeof window.grecaptcha.execute === 'function') {
    out.kind = 'recaptcha_v3';
  }
  return out;
}
"""


class CaptchaError(RuntimeError):
    pass


class CaptchaSolver:
    def __init__(self, cfg) -> None:
        c = cfg.get("captcha", {})
        self.cfg_captcha = c.as_dict() if hasattr(c, "as_dict") else dict(c or {})
        self.enabled = bool(c.get("enabled", True))
        self.provider = (c.get("provider") or "2captcha").lower()
        self.api_key = c.get("api_key", "") or ""
        self.base_url = (c.get("base_url", "") or "").rstrip("/")
        self.max_wait = int(c.get("max_wait", 180))
        self.poll = int(c.get("poll_interval", 5))
        self.soft_id = int(c.get("soft_id", 1))

        if self.enabled and not self.api_key:
            log.warning("captcha api_key missing — solver disabled")
            self.enabled = False

    # ------------------------------------------------------------ detect
    async def detect(self, page) -> tuple[str | None, str | None]:
        """Return (kind, sitekey). (None, None) = koi captcha nahi."""
        try:
            info = await page.evaluate(DETECT_JS)
        except Exception as e:  # noqa: BLE001
            log.debug("detect fail: %s", e)
            return None, None

        kind = info.get("kind")
        sitekey = info.get("sitekey")

        if kind and not sitekey:
            # DOM se dobara nikaalne ki koshish
            sitekey = await self._sitekey_from_dom(page, kind)
        if kind:
            log.info("captcha detected: %s (sitekey=%s)", kind, (sitekey or "?")[:18])
        return kind, sitekey

    @staticmethod
    async def _sitekey_from_dom(page, kind: str) -> str | None:
        sel = {
            "hcaptcha": "div.h-captcha, [data-hcaptcha-sitekey]",
            "turnstile": "[data-sitekey]",
            "recaptcha_v2": ".g-recaptcha, [data-sitekey]",
            "recaptcha_v3": "[data-sitekey]",
        }.get(kind, "[data-sitekey]")
        try:
            el = page.locator(sel).first
            return await el.get_attribute("data-sitekey", timeout=3000)
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------- solve
    async def solve(self, kind: str, sitekey: str, url: str,
                    action: str = "", min_score: float = 0.3) -> str:
        if not self.enabled:
            raise CaptchaError("solver disabled (no api key)")
        if not sitekey:
            raise CaptchaError(f"{kind} sitekey nahi mila — page manually dekhna padega")

        log.info("solving %s via %s ...", kind, self.provider)
        t0 = time.time()
        if self.provider == "2captcha":
            token = await self._2captcha(kind, sitekey, url, action, min_score)
        elif self.provider == "capsolver":
            token = await self._capsolver(kind, sitekey, url, action, min_score)
        elif self.provider in ("anticaptcha", "anti-captcha"):
            token = await self._anticaptcha(kind, sitekey, url, action, min_score)
        elif self.provider == "yescaptcha":
            token = await self._yescaptcha(kind, sitekey, url, action, min_score)
        elif self.provider in ("coinivo", "solvegate", "arkose-api"):
            token = await self._coinivo(kind, sitekey, url, action, min_score)
        else:
            raise CaptchaError(f"unknown provider: {self.provider}")

        log.info("solved in %.1fs (len=%s)", time.time() - t0, len(token or ""))
        if not token:
            raise CaptchaError("empty token")
        return token

    # -------------------------------------------------------- providers
    @staticmethod
    def _type_2c(kind: str) -> str:
        return {
            "hcaptcha": "hcaptcha",
            "recaptcha_v2": "userrecaptcha",
            "recaptcha_v3": "userrecaptcha",
            "turnstile": "turnstile",
        }[kind]

    async def _2captcha(self, kind, sitekey, url, action, min_score) -> str:
        method = self._type_2c(kind)
        data = {
            "key": self.api_key,
            "method": method,
            "sitekey": sitekey,
            "pageurl": url,
            "json": 1,
            "soft_id": self.soft_id,
        }
        if kind == "recaptcha_v3":
            data.update({"version": "v3", "action": action or "verify",
                         "min_score": min_score})
        if kind == "turnstile" and action:
            data["action"] = action

        async with net.client(timeout=45) as c:
            r = await c.post("https://2captcha.com/in.php", data=data)
            j = r.json()
            if j.get("status") != 1:
                raise CaptchaError(f"2captcha submit: {j.get('request')}")
            cid = j["request"]

            deadline = time.time() + self.max_wait
            while time.time() < deadline:
                await asyncio.sleep(self.poll)
                rr = await c.get("https://2captcha.com/res.php", params={
                    "key": self.api_key, "action": "get", "id": cid, "json": 1,
                })
                jj = rr.json()
                if jj.get("status") == 1:
                    return jj["request"]
                if jj.get("request") not in ("CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"):
                    raise CaptchaError(f"2captcha poll: {jj.get('request')}")
        raise CaptchaError("2captcha timeout")

    def _task_payload(self, kind, sitekey, url, action, min_score) -> dict:
        t = {
            "hcaptcha": "HCaptchaTaskProxyless",
            "recaptcha_v2": "RecaptchaV2TaskProxyless",
            "recaptcha_v3": "RecaptchaV3TaskProxyless",
            "turnstile": "AntiTurnstileTaskProxyLess",
        }[kind]
        d: dict = {"type": t, "websiteURL": url, "websiteKey": sitekey}
        if kind == "recaptcha_v3":
            d["pageAction"] = action or "verify"
            d["minScore"] = min_score
        if kind == "turnstile" and action:
            d["metadata"] = {"action": action}
        return d

    async def _capsolver(self, kind, sitekey, url, action, min_score) -> str:
        payload = {
            "clientKey": self.api_key,
            "task": self._task_payload(kind, sitekey, url, action, min_score),
        }
        async with net.client(timeout=45) as c:
            r = await c.post("https://api.capsolver.com/createTask", json=payload)
            j = r.json()
            if j.get("errorId"):
                raise CaptchaError(f"capsolver: {j.get('errorDescription')}")
            tid = j["taskId"]

            deadline = time.time() + self.max_wait
            while time.time() < deadline:
                await asyncio.sleep(self.poll)
                rr = await c.post("https://api.capsolver.com/getTaskResult",
                                  json={"clientKey": self.api_key, "taskId": tid})
                jj = rr.json()
                if jj.get("status") == "ready":
                    sol = jj.get("solution", {})
                    return sol.get("gRecaptchaResponse") or sol.get("token") or ""
                if jj.get("errorId"):
                    raise CaptchaError(f"capsolver: {jj.get('errorDescription')}")
        raise CaptchaError("capsolver timeout")

    async def _anticaptcha(self, kind, sitekey, url, action, min_score) -> str:
        task = self._task_payload(kind, sitekey, url, action, min_score)
        task["type"] = {
            "HCaptchaTaskProxyless": "HCaptchaTaskProxyless",
            "RecaptchaV2TaskProxyless": "RecaptchaV2TaskProxyless",
            "RecaptchaV3TaskProxyless": "RecaptchaV3TaskProxyless",
            "AntiTurnstileTaskProxyLess": "AntiTurnstileTaskProxyLess",
        }[task["type"]]
        async with net.client(timeout=45) as c:
            r = await c.post("https://api.anti-captcha.com/createTask",
                             json={"clientKey": self.api_key, "task": task})
            j = r.json()
            if j.get("errorId"):
                raise CaptchaError(f"anticaptcha: {j.get('errorDescription')}")
            tid = j["taskId"]

            deadline = time.time() + self.max_wait
            while time.time() < deadline:
                await asyncio.sleep(self.poll)
                rr = await c.post("https://api.anti-captcha.com/getTaskResult",
                                  json={"clientKey": self.api_key, "taskId": tid})
                jj = rr.json()
                if jj.get("status") == "ready":
                    sol = jj.get("solution", {})
                    return sol.get("gRecaptchaResponse") or sol.get("token") or ""
                if jj.get("errorId"):
                    raise CaptchaError(f"anticaptcha: {jj.get('errorDescription')}")
        raise CaptchaError("anticaptcha timeout")

    async def _yescaptcha(self, kind, sitekey, url, action, min_score) -> str:
        payload = {
            "clientKey": self.api_key,
            "task": self._task_payload(kind, sitekey, url, action, min_score),
        }
        async with net.client(timeout=45) as c:
            r = await c.post("https://api.yescaptcha.com/createTask", json=payload)
            j = r.json()
            if j.get("errorId"):
                raise CaptchaError(f"yescaptcha: {j.get('errorDescription')}")
            tid = j["taskId"]

            deadline = time.time() + self.max_wait
            while time.time() < deadline:
                await asyncio.sleep(self.poll)
                rr = await c.post("https://api.yescaptcha.com/getTaskResult",
                                  json={"clientKey": self.api_key, "taskId": tid})
                jj = rr.json()
                if jj.get("status") == "ready":
                    sol = jj.get("solution", {})
                    return sol.get("gRecaptchaResponse") or sol.get("token") or ""
        raise CaptchaError("yescaptcha timeout")

    # ------------------------------------------------- coinivo / SolveGate
    # API:  POST {base}/v1/solve  {gate, sitekey, url, async:true}  -> {id, status:pending}
    #       GET  {base}/v1/solve/{id}                              -> {status:solved, token}
    # Auth: X-API-Key header.
    _GATE = {
        "turnstile": "turnstile",
        "hcaptcha": "hcaptcha",
        "recaptcha_v2": "recaptcha_v2",
        "recaptcha_v3": "recaptcha_v3",
    }

    async def _coinivo(self, kind, sitekey, url, action, min_score) -> str:
        if not self.base_url:
            raise CaptchaError("CAPTCHA_BASE_URL khaali hai (coinivo provider ke liye zaroori)")

        gate = self._GATE.get(kind, kind)
        payload: dict = {
            "gate": gate,
            "sitekey": sitekey,
            "url": url,
            "async": True,
        }
        # optional knobs (config.yaml -> captcha.*)
        route = (self.cfg_captcha.get("proxy_route") or "").strip()
        if route:
            payload["proxy"] = route
        if action:
            payload["action"] = action
        if kind == "recaptcha_v3" and min_score:
            payload["min_score"] = min_score

        headers = {"X-API-Key": self.api_key, "Content-Type": "application/json"}
        timeout = httpx.Timeout(60.0, connect=20.0)

        async with net.client(timeout=timeout, headers=headers) as c:
            job_id = ""
            for attempt in range(3):
                try:
                    r = await c.post(f"{self.base_url}/v1/solve", json=payload)
                except httpx.HTTPError as e:
                    log.warning("coinivo submit attempt %s failed: %s", attempt + 1, e)
                    await asyncio.sleep(2 * (attempt + 1))
                    continue

                if r.status_code in (429, 500, 502, 503, 504):
                    log.warning("coinivo submit HTTP %s, retry", r.status_code)
                    await asyncio.sleep(2 * (attempt + 1))
                    continue

                if r.status_code >= 400:
                    raise CaptchaError(f"coinivo submit HTTP {r.status_code}: {r.text[:180]}")

                j = r.json()
                job_id = str(j.get("id") or j.get("job_id") or "")
                st = (j.get("status") or "").lower()

                # kabhi kabhi seedha token hi aata hai (pool hit)
                if st == "solved" or j.get("token"):
                    return j.get("token") or j.get("solution") or ""

                if not job_id:
                    raise CaptchaError(f"coinivo: job id nahi mila -> {str(j)[:180]}")
                break

            if not job_id:
                raise CaptchaError("coinivo: submit fail (3 attempts)")

            log.debug("coinivo job %s submitted, polling...", job_id)
            deadline = time.time() + self.max_wait
            fails = 0
            while time.time() < deadline:
                await asyncio.sleep(self.poll)
                try:
                    rr = await c.get(f"{self.base_url}/v1/solve/{job_id}")
                    d = rr.json()
                except Exception as e:  # noqa: BLE001
                    fails += 1
                    if fails > 6:
                        raise CaptchaError(f"coinivo poll fail: {e}") from e
                    continue

                st = (d.get("status") or "").lower()
                if st == "solved":
                    tok = d.get("token") or d.get("solution") or d.get("gRecaptchaResponse") or ""
                    if not tok:
                        raise CaptchaError(f"coinivo solved but token khaali: {str(d)[:150]}")
                    log.info("coinivo solved (mode=%s)", d.get("mode", "?"))
                    return tok
                if st in ("failed", "error", "cancelled"):
                    raise CaptchaError(f"coinivo failed: {d.get('error') or str(d)[:150]}")

        raise CaptchaError(f"coinivo timeout ({self.max_wait}s)")

    # ------------------------------------------------------------ inject
    INJECT_JS = """
([kind, token]) => {
  const setVal = (el, val) => {
    const setter = Object.getOwnPropertyDescriptor(
      el.constructor.prototype, 'value')?.set;
    setter ? setter.call(el, val) : (el.value = val);
    el.dispatchEvent(new Event('input',  {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  };

  const names = {
    hcaptcha:     ['h-captcha-response', 'g-recaptcha-response'],
    recaptcha_v2: ['g-recaptcha-response'],
    recaptcha_v3: ['g-recaptcha-response'],
    turnstile:    ['cf-turnstile-response'],
  }[kind] || ['g-recaptcha-response'];

  let filled = 0;
  for (const n of names) {
    for (const el of document.querySelectorAll(`textarea[name="${n}"], input[name="${n}"]`)) {
      setVal(el, token); filled++;
    }
    if (!filled) {
      const ta = document.createElement('textarea');
      ta.name = n; ta.id = n; ta.style.display = 'none';
      ta.value = token; document.body.appendChild(ta); filled++;
    }
  }

  // callback fire karo
  try {
    if (kind === 'hcaptcha' && window.hcaptcha) {
      const w = document.querySelector('[data-hcaptcha-widget-id]');
      if (w) window.hcaptcha.getResponse(w.getAttribute('data-hcaptcha-widget-id'));
    }
    if (window.___grecaptcha_cfg) {
      const clients = window.___grecaptcha_cfg.clients || {};
      for (const k of Object.keys(clients)) {
        const c = clients[k];
        const walk = (o, d=0) => {
          if (!o || d > 4) return;
          for (const kk of Object.keys(o)) {
            const v = o[kk];
            if (v && typeof v.callback === 'function') { try { v.callback(token); } catch(e){} }
            if (v && typeof v === 'object') walk(v, d+1);
          }
        };
        walk(c);
      }
    }
  } catch (e) {}

  return filled;
}
"""

    async def inject(self, page, kind: str, token: str) -> None:
        try:
            n = await page.evaluate(self.INJECT_JS, [kind, token])
            log.info("token injected (%s field)", n)
        except Exception as e:  # noqa: BLE001
            log.warning("inject fail: %s", e)

    # ------------------------------------------------------ full flow
    async def solve_if_present(self, page) -> bool:
        """Detect -> solve -> inject. True = kuch solve hua."""
        if not self.enabled:
            return False
        kind, sitekey = await self.detect(page)
        if not kind:
            return False
        token = await self.solve(kind, sitekey, page.url)
        await self.inject(page, kind, token)
        return True

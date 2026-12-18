"""Browser factory — local Chromium ya remote CDP (Browserless/BrightData/ZenRows).

Do modes:
  cdp   -> BROWSER_CDP_URL se connect. Traffic unke infra se jata hai, hamare
           sandbox IP se nahi. Isliye "yahan se run karo" is mode me kaam karta hai.
  local -> apne machine pe chromium launch. Sandbox/datacenter IP = Cloudflare
           turant flag karega. Sirf selector testing ke liye.

Stealth: webdriver flag, chrome runtime, permissions, plugins, webgl vendor,
          canvas noise, audio ctx, languages, timezone.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from . import logger, net

log = logger.get("browser")

UAS = [
    # Windows 11 / Chrome 131-133
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    # macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
]

LOCALES = ["en-US", "en-GB", "en-IN"]

# ---------------------------------------------------------------- stealth
STEALTH_JS = r"""
// ---- 1. webdriver flag ----
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
delete Object.getPrototypeOf(navigator).webdriver;

// ---- 2. chrome runtime ----
if (!window.chrome) window.chrome = {};
window.chrome.runtime = window.chrome.runtime || {};
window.chrome.app = window.chrome.app || {
  isInstalled: false, InstallState: {DISABLED: 'disabled'},
  RunningState: {RUNNING: 'running'}
};
window.chrome.csi = window.chrome.csi || function(){ return {}; };
window.chrome.loadTimes = window.chrome.loadTimes || function(){
  return {requestTime: Date.now()/1000, startLoadTime: Date.now()/1000,
          commitLoadTime: Date.now()/1000, finishDocumentLoadTime: Date.now()/1000,
          finishLoadTime: Date.now()/1000, firstPaintTime: Date.now()/1000,
          firstPaintAfterLoadTime: 0, navigationType: 'Other',
          wasFetchedViaSpdy: true, wasNpnNegotiated: true,
          npnNegotiatedProtocol: 'h2', wasAlternateProtocolAvailable: false,
          connectionInfo: 'h2'};
};

// ---- 3. permissions ----
const origQuery = window.navigator.permissions.query;
window.navigator.permissions.query = (params) => (
  params.name === 'notifications'
    ? Promise.resolve({state: Notification.permission, onchange: null})
    : origQuery(params)
);

// ---- 4. plugins (Chrome PDF viewer) ----
Object.defineProperty(navigator, 'plugins', {
  get: () => {
    const arr = [
      {name: 'PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'},
      {name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'},
      {name: 'Chromium PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'},
    ];
    arr.item = (i) => arr[i];
    arr.namedItem = (n) => arr.find(x => x.name === n);
    arr.refresh = () => {};
    return arr;
  }
});

// ---- 5. languages ----
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'platform', {get: () => '__PLATFORM__'});
Object.defineProperty(navigator, 'vendor', {get: () => 'Google Inc.'});

// ---- 6. hardware ----
Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8});
Object.defineProperty(navigator, 'deviceMemory', {get: () => 8});
Object.defineProperty(navigator, 'maxTouchPoints', {get: () => 0});

// ---- 7. WebGL vendor / renderer ----
const getParam = WebGLRenderingContext.prototype.getParameter;
WebGLRenderingContext.prototype.getParameter = function(p) {
  if (p === 37445) return 'Google Inc. (Intel)';
  if (p === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)';
  return getParam.call(this, p);
};
const getParam2 = WebGL2RenderingContext.prototype.getParameter;
WebGL2RenderingContext.prototype.getParameter = function(p) {
  if (p === 37445) return 'Google Inc. (Intel)';
  if (p === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)';
  return getParam2.call(this, p);
};

// ---- 8. canvas noise (deterministic per session) ----
(() => {
  const seed = Math.floor(Math.random() * 1000);
  const orig = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function(...args) {
    const ctx = this.getContext('2d');
    if (ctx) {
      const img = ctx.getImageData(0, 0, Math.min(this.width, 20), Math.min(this.height, 20));
      for (let i = 0; i < img.data.length; i += 4) {
        img.data[i] = (img.data[i] + seed) % 256;
      }
      ctx.putImageData(img, 0, 0);
    }
    return orig.apply(this, args);
  };
})();

// ---- 9. AudioContext ----
(() => {
  const orig = AudioBuffer.prototype.getChannelData;
  AudioBuffer.prototype.getChannelData = function(...args) {
    const d = orig.apply(this, args);
    for (let i = 0; i < d.length; i += 100) d[i] = d[i] + 1e-7;
    return d;
  };
})();

// ---- 10. iframe contentWindow consistency ----
try {
  Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
    get() { return window; }
  });
} catch (e) {}

// ---- 11. Notification permission ----
if (window.Notification) {
  Object.defineProperty(Notification, 'permission', {get: () => 'default'});
}
"""


@dataclass
class Session:
    """Ek account ka browser session."""

    browser: Browser
    context: BrowserContext
    page: Page
    mode: str
    proxy_url: str = ""
    _chain_stop: object = None

    async def close(self) -> None:
        try:
            await self.context.close()
        except Exception:  # noqa: BLE001
            pass
        # CDP browser ko band nahi karte (shared ho sakta hai)
        if self.mode == "local":
            try:
                await self.browser.close()
            except Exception:  # noqa: BLE001
                pass
        if self._chain_stop:
            try:
                await self._chain_stop()  # type: ignore[operator]
            except Exception:  # noqa: BLE001
                pass
            self._chain_stop = None


class BrowserFactory:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.b = cfg.get("browser", {})
        self.mode = (self.b.get("mode") or "local").lower()
        self.cdp_url = self.b.get("cdp_url", "") or ""
        self.headless = bool(self.b.get("headless", False))
        self.slow_mo = int(self.b.get("slow_mo", 0))
        self.stealth = bool(self.b.get("stealth", True))
        self.extra_args = list(self.b.get("extra_args") or [])
        self.fallback_local = bool(self.b.get("fallback_local", True))
        self.block_heavy = bool(self.b.get("block_heavy", True))
        self._pw = None

    # ------------------------------------------------------------ boot
    async def start(self) -> None:
        if self._pw is None:
            self._pw = await async_playwright().start()
            log.info("playwright started (mode=%s)", self.mode)

    async def stop(self) -> None:
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None

    # --------------------------------------------------------- launch
    def _viewport(self) -> dict:
        v = self.b.get("viewport", {}) or {}
        return {
            "width": int(v.get("width", 1440)) + random.randint(-40, 40),
            "height": int(v.get("height", 900)) + random.randint(-30, 30),
        }

    def _ua(self) -> str:
        ua = self.b.get("user_agent", "") or ""
        return ua or random.choice(UAS)

    @staticmethod
    def _platform_for(ua: str) -> str:
        """UA ke hisaab se platform — mismatch = red flag."""
        if "Windows" in ua:
            return "Win32"
        if "Macintosh" in ua or "Mac OS X" in ua:
            return "MacIntel"
        if "Linux" in ua:
            return "Linux x86_64"
        return "Win32"

    def _stealth(self, ua: str) -> str:
        return STEALTH_JS.replace("__PLATFORM__", self._platform_for(ua))

    async def _context_kwargs(self, proxy_url: str = "") -> dict:
        kw: dict[str, Any] = {
            "viewport": self._viewport(),
            "user_agent": self._ua(),
            "locale": random.choice(LOCALES) if not self.b.get("locale") else self.b.get("locale"),
            "timezone_id": self.b.get("timezone", "Asia/Kolkata"),
            "device_scale_factor": random.choice([1, 1, 1.25]),
            "is_mobile": False,
            "has_touch": False,
            "java_script_enabled": True,
            "color_scheme": random.choice(["light", "light", "dark"]),
        }
        if proxy_url:
            from .proxies import ProxyPool

            kw["proxy"] = ProxyPool.parse(proxy_url)
        elif net.gateway():
            # sandbox: direct egress nahi hai, sirf gateway hai
            kw["proxy"] = {"server": net.gateway()}
        return kw

    async def _tune(self, page) -> None:
        """Slow residential link pe page jaldi load ho — heavy assets band karo."""
        if not self.block_heavy:
            return
        blocked_types = {"image", "media", "font"}
        blocked_hosts = (
            "facebook.net", "facebook.com/tr", "connect.facebook.net",
            "google-analytics.com", "googletagmanager.com", "doubleclick.net",
            "segment.io", "segment.com", "sentry.io", "hotjar.com",
            "clarity.ms", "intercom.io", "fullstory.com",
        )

        async def _route(route):
            req = route.request
            try:
                if req.resource_type in blocked_types:
                    await route.abort()
                    return
                url = req.url.lower()
                if any(h in url for h in blocked_hosts):
                    await route.abort()
                    return
            except Exception:  # noqa: BLE001
                pass
            await route.continue_()

        try:
            await page.route("**/*", _route)
        except Exception:  # noqa: BLE001
            pass

    async def new_session(self, proxy_url: str = "", storage_state: str = "") -> Session:
        assert self._pw is not None, "start() pehle call karo"

        # ---------- remote CDP ----------
        if self.mode == "cdp" and self.cdp_url:
            try:
                browser = await self._pw.chromium.connect_over_cdp(
                    self.cdp_url,
                    slow_mo=self.slow_mo,
                    timeout=60_000,
                )
                kw = await self._context_kwargs()
                if storage_state:
                    kw["storage_state"] = storage_state
                ctx = await browser.new_context(**kw)
                if self.stealth:
                    await ctx.add_init_script(self._stealth(kw["user_agent"]))
                page = await ctx.new_page()
                page.set_default_timeout(45_000)
                await self._tune(page)
                log.info("remote browser connected (CDP)")
                return Session(browser, ctx, page, "cdp", proxy_url)
            except Exception as e:  # noqa: BLE001
                log.error("CDP connect fail: %s", e)
                if not self.fallback_local:
                    raise
                log.warning("local mode pe fallback kar raha hoon")

        # ---------- local ----------
        # proxy context.proxy se lagta hai (neeche _context_kwargs me), launch args se nahi
        args = list(self.extra_args)

        launch_kw: dict[str, Any] = dict(
            headless=self.headless,
            slow_mo=self.slow_mo,
            args=args,
            chromium_sandbox=False,
        )
        # system Chromium use karna ho (Playwright ka bundled download nahi hai)
        exe = self.b.get("executable_path") or ""
        if exe:
            launch_kw["executable_path"] = exe
        browser = await self._pw.chromium.launch(**launch_kw)

        # residential proxy + gateway => local chaining proxy (Chromium ek hi
        # proxy le sakta hai, isliye chaining local proxy se hoti hai)
        chain_stop = None
        ctx_proxy = proxy_url
        if proxy_url and net.gateway():
            from .chain_proxy import start as start_chain

            try:
                ctx_proxy, chain_stop = await start_chain(proxy_url)
                log.info("residential proxy chained via local relay")
            except Exception as e:  # noqa: BLE001
                log.warning("chain proxy start fail (%s) -> gateway only", e)
                ctx_proxy = ""

        kw = await self._context_kwargs(ctx_proxy)
        if storage_state:
            kw["storage_state"] = storage_state
        ctx = await browser.new_context(**kw)
        if self.stealth:
            await ctx.add_init_script(self._stealth(kw["user_agent"]))
        page = await ctx.new_page()
        page.set_default_timeout(60_000)
        await self._tune(page)
        log.info("local chromium launched (headless=%s)", self.headless)
        sess = Session(browser, ctx, page, "local", proxy_url)
        sess._chain_stop = chain_stop
        return sess


# ------------------------------------------------------------- helpers
async def save_session(session: Session, path) -> None:
    await session.context.storage_state(path=str(path))


async def load_session(pw, path, proxy_url: str = "") -> Session:
    """Saved storage_state se browser kholo (account re-check ke liye)."""
    browser = await pw.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
    kw: dict[str, Any] = {"storage_state": str(path)}
    if proxy_url:
        from .proxies import ProxyPool

        kw["proxy"] = ProxyPool.parse(proxy_url)
    ctx = await browser.new_context(**kw)
    page = await ctx.new_page()
    return Session(browser, ctx, page, "local", proxy_url)

"""Proxy pool — sticky sessions, rotation, health check.

Do modes:
  1. PROXY_LIST  -> static list, har account ko ek proxy
  2. PROXY_API_URL -> rotating provider API (BrightData/Smartproxy/Oxylabs style)
                      API response me {ip} {port} {user} {pass} ya full URL hona chahiye

Sticky: agar proxy string me `{session}` hai to har account ke liye ek unique
session-id daal dete hain -> provider same IP pe pin kar deta hai.
"""

from __future__ import annotations

import asyncio
import random
import re
import string
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

from . import logger, net

log = logger.get("proxy")


@dataclass
class Proxy:
    url: str
    bad: int = 0
    latency_ms: int = 0
    ip: str = ""
    alive: bool = True
    used_by: list[str] = field(default_factory=list)

    @property
    def server(self) -> dict:
        """Playwright proxy dict."""
        return {"server": self.url}

    def __str__(self) -> str:
        return self.ip or self.url.split("@")[-1]


class ProxyPool:
    def __init__(self, cfg) -> None:
        p = cfg.get("proxy", {})
        self.static: list[str] = list(p.get("list", []) or [])
        self.api_url: str = p.get("api_url", "") or ""
        self.sticky: bool = bool(p.get("sticky", True))
        self.check_url: str = p.get("check_url", "https://api.ipify.org?format=json")
        self.timeout: int = int(p.get("check_timeout", 20))
        self.max_bad: int = int(p.get("max_bad", 3))
        self.country: str = p.get("country", "")
        self._lock = asyncio.Lock()
        self._rr = 0  # round-robin counter

    # ------------------------------------------------------------ build
    @staticmethod
    def _session_id() -> str:
        return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))

    def _materialize(self, raw: str, session: str) -> str:
        if "{session}" in raw:
            return raw.replace("{session}", session)
        if "{country}" in raw:
            return raw.replace("{country}", self.country or "us")
        return raw

    async def _fetch_api(self, session: str) -> str | None:
        """Rotating provider API se ek proxy string lo."""
        url = self.api_url
        url = url.replace("{session}", session).replace("{country}", self.country or "us")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.get(url)
                r.raise_for_status()
                txt = r.text.strip()
                # JSON response bhi handle karo
                if txt.startswith("{"):
                    import json

                    d = json.loads(txt)
                    for key in ("proxy", "url", "http", "https"):
                        if d.get(key):
                            return str(d[key])
                    if d.get("ip") and d.get("port"):
                        u = d.get("username") or d.get("user") or ""
                        pw = d.get("password") or d.get("pass") or ""
                        auth = f"{u}:{pw}@" if u else ""
                        return f"http://{auth}{d['ip']}:{d['port']}"
                # plain "host:port:user:pass" ya "http://..."
                if txt.count(":") == 3 and "://" not in txt:
                    host, port, user, pw = txt.split(":")
                    return f"http://{user}:{pw}@{host}:{port}"
                return txt
        except Exception as e:  # noqa: BLE001
            log.warning("proxy API fail: %s", e)
            return None

    # ------------------------------------------------------------ pool
    async def acquire(self, account_id: str) -> Proxy | None:
        """Ek account ke liye proxy do. Koi na ho to None (= direct)."""
        async with self._lock:
            session = self._session_id()

            # 1) static list -- round-robin
            if self.static:
                raw_tpl = self.static[self._rr % len(self.static)]
                self._rr += 1
                raw = self._materialize(raw_tpl, session)
                return Proxy(url=raw)

            # 2) rotating API
            if self.api_url:
                raw = await self._fetch_api(session)
                if raw:
                    return Proxy(url=raw)

        return None

    # ---------------------------------------------------------- health
    @staticmethod
    def parse(url: str) -> dict:
        """http://user:pass@host:port -> playwright proxy dict."""
        u = urlparse(url)
        if not u.hostname:
            return {"server": url}
        server = f"{u.scheme}://{u.hostname}"
        if u.port:
            server += f":{u.port}"
        d = {"server": server}
        if u.username:
            d["username"] = u.username
        if u.password:
            d["password"] = u.password
        return d

    async def health_check(self, proxy: Proxy) -> bool:
        """Proxy se public IP pucho. Fail = dead.

        Note: sandbox me direct TCP nahi hota, isliye gateway -> proxy ->
        target chain use karte hain (httpx chaining support nahi karta).
        """
        try:
            t0 = asyncio.get_event_loop().time()
            code, body = await net.chain_get_async(
                proxy.url, self.check_url, timeout=self.timeout)
            if code >= 400 or code == 0:
                raise RuntimeError(f"HTTP {code}: {body[:80]}")
            m = re.search(r'"(?:ip|query)"\s*:\s*"([^"]+)"', body)
            proxy.ip = m.group(1) if m else body.strip()[:40]
            proxy.latency_ms = int((asyncio.get_event_loop().time() - t0) * 1000)
            proxy.alive = True
            log.info("proxy OK  %-18s %sms", proxy.ip, proxy.latency_ms)
            return True
        except Exception as e:  # noqa: BLE001
            proxy.bad += 1
            proxy.alive = proxy.bad < self.max_bad
            log.warning("proxy DEAD (%s/%s) %s: %s", proxy.bad, self.max_bad, proxy, e)
            return False

    async def preflight(self, n: int = 3) -> int:
        """Shuru me pool check karo -- faltu accounts waste na ho."""
        if not self.static and not self.api_url:
            log.warning("koi proxy nahi -- direct connection (flag hone ka high chance)")
            return 0

        ok = 0
        for _ in range(min(n, max(1, len(self.static) or n))):
            p = await self.acquire(f"preflight-{ok}")
            if p and await self.health_check(p):
                ok += 1
        log.info("preflight: %s/%s proxies alive", ok, n)
        return ok

"""Email / OTP module — catch-all IMAP + temp-mail API.

Do modes:
  imap     -> apna domain (Cloudflare catch-all) + Gmail IMAP. Sabse reliable.
  tempmail -> public temp-mail API (mail.tm). Free, par domains already burned ho sakte hain.

Env:
  IMAP_HOST / IMAP_USER / IMAP_PASS / MAIL_DOMAIN
  MAIL_API_BASE (optional, default https://api.mail.tm)
"""

from __future__ import annotations

import asyncio
import email
import imaplib
import random
import re
import string
import time
from dataclasses import dataclass
from email.header import decode_header

import httpx

from . import logger, net

log = logger.get("email")


# ------------------------------------------------------------ helpers
def _decode(raw) -> str:
    if raw is None:
        return ""
    out = []
    for part, enc in decode_header(raw):
        if isinstance(part, bytes):
            out.append(part.decode(enc or "utf-8", "ignore"))
        else:
            out.append(part)
    return "".join(out)


def _body(msg) -> str:
    chunks: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                try:
                    payload = part.get_payload(decode=True)
                    if payload:
                        chunks.append(payload.decode(
                            part.get_content_charset() or "utf-8", "ignore"))
                except Exception:  # noqa: BLE001
                    continue
    else:
        try:
            payload = msg.get_payload(decode=True)
            chunks.append(payload.decode(
                msg.get_content_charset() or "utf-8", "ignore") if payload else "")
        except Exception:  # noqa: BLE001
            chunks.append(str(msg.get_payload()))
    return "\n".join(chunks)


def _flat(v) -> str:
    """mail.tm body field str bhi ho sakta hai, list bhi."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return "\n".join(_flat(x) for x in v)
    return str(v)


@dataclass
class Otp:
    code: str | None = None
    link: str | None = None
    subject: str = ""
    sender: str = ""
    received_at: float = 0.0

    def __bool__(self) -> bool:
        return bool(self.code or self.link)


# ============================================================== IMAP
class ImapMailer:
    def __init__(self, cfg) -> None:
        e = cfg.get("email", {})
        self.host = e.get("imap_host", "imap.gmail.com")
        self.port = int(e.get("imap_port", 993) or 993)
        self.user = e.get("imap_user", "")
        self.password = e.get("imap_pass", "")
        self.domain = e.get("mail_domain", "")
        self.address_mode = (e.get("address_mode") or "auto").lower()
        self.hints = [h.lower() for h in (e.get("subject_hints") or [])]
        self.code_re = re.compile(e.get("otp_regex", r"\b(\d{4,8})\b"))
        self.link_re = re.compile(
            e.get("link_regex",
                  r"https?://[^\s\"'<>]*(?:verify|confirm|token|activate)[^\s\"'<>]*"))
        self.timeout = int(e.get("wait_timeout", 300))
        self.poll = int(e.get("poll_every", 5))
        self.mode = e.get("mode", "auto")

    # ------------------------------------------------------- address
    PUBLIC_DOMAINS = {
        "gmail.com", "googlemail.com", "outlook.com", "hotmail.com",
        "yahoo.com", "proton.me", "protonmail.com", "icloud.com",
    }

    def _use_plus(self) -> bool:
        """Single mailbox (Gmail etc.) -> user+tag@domain, warna catch-all."""
        if self.address_mode == "plus":
            return True
        if self.address_mode == "catchall":
            return False
        # auto: domain public mailbox ka hai aur imap_user usi domain pe hai
        dom = (self.domain or "").lower()
        user_dom = self.user.split("@")[-1].lower() if "@" in self.user else ""
        return bool(user_dom) and (dom == user_dom or dom in self.PUBLIC_DOMAINS)

    def new_address(self) -> str:
        tag = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))
        if self._use_plus() and "@" in self.user:
            local, dom = self.user.split("@", 1)
            # Gmail: dots ignore hote hain, isliye local part waisa hi rakho
            return f"{local}+{tag}@{dom}"
        return f"{tag}@{self.domain}"

    # ----------------------------------------------------- connection
    def _connect(self) -> imaplib.IMAP4_SSL:
        box = net.imap_connect(self.host, self.port)
        box.login(self.user, self.password)
        box.select("INBOX")
        return box

    def _fetch_since(self, since_ts: float) -> list:
        """since_ts ke baad ki mails."""
        box = self._connect()
        try:
            since = time.strftime("%d-%b-%Y", time.localtime(since_ts))
            _, data = box.search(None, f'(SINCE "{since}")')
            ids = data[0].split() if data and data[0] else []
            out = []
            for num in reversed(ids[-60:]):
                _, raw = box.fetch(num, "(RFC822)")
                if not raw or not raw[0]:
                    continue
                msg = email.message_from_bytes(raw[0][1])
                out.append(msg)
            return out
        finally:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass

    # --------------------------------------------------------- wait
    async def wait_for(self, addr: str, since_ts: float | None = None) -> Otp:
        since = since_ts or (time.time() - 30)
        deadline = time.time() + self.timeout
        addr_l = addr.lower()

        while time.time() < deadline:
            try:
                mails = await asyncio.to_thread(self._fetch_since, since)
            except Exception as e:  # noqa: BLE001
                log.warning("imap error: %s", e)
                await asyncio.sleep(self.poll)
                continue

            for msg in mails:
                to = (_decode(msg.get("To")) + " " + _decode(msg.get("Delivered-To"))
                      + " " + _decode(msg.get("Cc"))).lower()
                if addr_l not in to:
                    continue

                subj = _decode(msg.get("Subject"))
                if self.hints and not any(h in subj.lower() for h in self.hints):
                    # subject match na ho to body me bhi dekh lo
                    pass

                body = _body(msg)
                otp = Otp(subject=subj, sender=_decode(msg.get("From")),
                          received_at=time.time())

                m = self.code_re.search(body) or self.code_re.search(subj)
                if m:
                    otp.code = m.group(1)

                lm = self.link_re.search(body)
                if lm:
                    otp.link = lm.group(0).rstrip(".,)\"'")

                if otp:
                    log.info("OTP mila → code=%s link=%s", otp.code,
                             "yes" if otp.link else "no")
                    return otp

            await asyncio.sleep(self.poll)

        log.warning("OTP timeout (%ss) for %s", self.timeout, addr)
        return Otp()


# ========================================================== TEMP MAIL
class TempMailer:
    """mail.tm compatible API."""

    def __init__(self, cfg) -> None:
        e = cfg.get("email", {})
        self.base = (e.get("api_base") or "https://api.mail.tm").rstrip("/")
        # address -> {pw, tok}. Resume ke baad bhi mailbox khul sake.
        self.creds_path = cfg.path("data", "tempmail_creds.json")
        self.code_re = re.compile(e.get("otp_regex", r"\b(\d{4,8})\b"))
        self.link_re = re.compile(
            e.get("link_regex",
                  r"https?://[^\s\"'<>]*(?:verify|confirm|token|activate)[^\s\"'<>]*"))
        self.timeout = int(e.get("wait_timeout", 300))
        self.poll = int(e.get("poll_every", 5))
        self._creds: dict[str, dict] = {}
        self._load_creds()

    # ---------------------------------------------------- creds store
    def _load_creds(self) -> None:
        try:
            import json
            if self.creds_path.exists():
                self._creds = json.loads(self.creds_path.read_text("utf-8")) or {}
        except Exception as e:  # noqa: BLE001
            log.warning("tempmail creds load: %s", e)

    def _save_creds(self) -> None:
        try:
            import json
            self.creds_path.write_text(
                json.dumps(self._creds, indent=1, ensure_ascii=False), "utf-8")
        except Exception as e:  # noqa: BLE001
            log.warning("tempmail creds save: %s", e)

    async def new_address(self) -> str:
        async with net.client(timeout=30) as c:
            doms = (await c.get(f"{self.base}/domains")).json()
            domain = doms["hydra:member"][0]["domain"]
            local = "".join(random.choices(
                string.ascii_lowercase + string.digits, k=14))
            addr = f"{local}@{domain}"
            pw = "".join(random.choices(string.ascii_letters + string.digits, k=18))

            r = await c.post(f"{self.base}/accounts",
                             json={"address": addr, "password": pw})
            r.raise_for_status()

            tok = (await c.post(f"{self.base}/token",
                                json={"address": addr, "password": pw})).json()
            self._creds[addr] = {"pw": pw, "token": tok["token"]}
            self._save_creds()
            log.info("tempmail ready: %s", addr)
            return addr

    async def wait_for(self, addr: str, since_ts: float | None = None) -> Otp:
        cred = self._creds.get(addr)
        if not cred:
            raise RuntimeError(f"unknown temp address {addr}")
        headers = {"Authorization": f"Bearer {cred['token']}"}
        deadline = time.time() + self.timeout

        async with net.client(timeout=30, headers=headers) as c:
            while time.time() < deadline:
                try:
                    msgs = (await c.get(f"{self.base}/messages")).json()
                    items = msgs.get("hydra:member", [])
                    for m in items:
                        detail = (await c.get(
                            f"{self.base}/messages/{m['id']}")).json()
                        if since_ts:
                            try:
                                from datetime import datetime
                                iso = detail.get("createdAt") or m.get("createdAt") or ""
                                ts = datetime.fromisoformat(
                                    iso.replace("Z", "+00:00")).timestamp()
                                if ts < since_ts - 120:
                                    continue
                            except Exception:  # noqa: BLE001
                                pass
                        body = _flat(detail.get("text")) or _flat(detail.get("html"))
                        subj = str(detail.get("subject") or "")
                        otp = Otp(subject=subj,
                                  sender=str(detail.get("from", "")),
                                  received_at=time.time())
                        cm = self.code_re.search(body) or self.code_re.search(subj)
                        if cm:
                            otp.code = cm.group(1)
                        lm = self.link_re.search(body)
                        if lm:
                            otp.link = lm.group(0).rstrip(".,)\"'")
                        if otp:
                            log.info("OTP mila (tempmail) code=%s", otp.code)
                            return otp
                except Exception as e:  # noqa: BLE001
                    log.warning("tempmail poll: %s", e)
                await asyncio.sleep(self.poll)

        return Otp()


class GuerrillaMailer:
    """guerrillamail — koi auth nahi, sirf sid_token. Domain rotate ho sakta hai.

    Domains: guerrillamail.com / .net / .org / .biz / grr.la /
             guerrillamailblock.com / pokemail.net / spam4.me / guerrillamail.de
    """

    API = "https://api.guerrillamail.com/ajax.php"
    # NOTE: API in domains ko accept karta hai, par address hamesha
    # @guerrillamailblock.com hi banta hai (single inbox).
    DOMAINS = ["grr.la", "guerrillamail.com", "pokemail.net", "spam4.me"]

    def __init__(self, cfg) -> None:
        e = cfg.get("email", {})
        self.rotate = bool(e.get("rotate_domains", True))
        doms = e.get("guerrilla_domains") or []
        if doms:
            self.DOMAINS = list(doms)
        self.site = e.get("guerrilla_domain") or random.choice(self.DOMAINS)
        self._used: set[str] = set()
        self.code_re = re.compile(e.get("otp_regex", r"\b(\d{4,8})\b"))
        self.link_re = re.compile(
            e.get("link_regex",
                  r"https?://[^\s\"'<>]*(?:verify|confirm|token|activate)[^\s\"'<>]*"))
        self.timeout = int(e.get("wait_timeout", 300))
        self.poll = int(e.get("poll_every", 5))
        self.creds_path = cfg.path("data", "guerrilla.json")
        self._box: dict = {}

    # ------------------------------------------------------------ api
    async def _call(self, **params) -> dict:
        params.setdefault("lang", "en")
        if self._box.get("sid_token"):
            params.setdefault("sid_token", self._box["sid_token"])
        async with net.client(timeout=30) as c:
            r = await c.get(self.API, params=params)
            r.raise_for_status()
            return r.json()

    async def new_address(self) -> str:
        """Naya address. Guerrilla default pe SAME inbox deta hai, isliye
        set_email_user se local part random karte hain (warna "Meta Account
        already exists" milta hai)."""
        site = random.choice(self.DOMAINS) if self.rotate and not self.site else self.site
        self.site = site
        await self._call(f="get_email_address", site=site)

        addr = ""
        for _ in range(6):
            local = "".join(random.choices(
                string.ascii_lowercase + string.digits, k=11))
            if local in self._used:
                continue
            d = await self._call(f="set_email_user", email_user=local, site=site)
            got = (d or {}).get("email_addr") or ""
            if got and got not in self._used:
                addr = got
                self._used.add(got)
                break
        if not addr:
            d = await self._call(f="get_email_address", site=site)
            addr = d["email_addr"]
            self._used.add(addr)

        d_token = d if isinstance(d, dict) else {}
        self._box = {"email": addr,
                     "sid_token": d_token.get("sid_token") or self._box.get("sid_token", "")}
        try:
            import json
            self.creds_path.write_text(json.dumps(self._box), "utf-8")
        except Exception:  # noqa: BLE001
            pass
        log.info("guerrilla ready: %s", d["email_addr"])
        return d["email_addr"]

    async def wait_for(self, addr: str, since_ts: float | None = None) -> Otp:
        deadline = time.time() + self.timeout
        seen: set[str] = set()
        while time.time() < deadline:
            try:
                lst = await self._call(f="check_email", seq="0")
                for m in lst.get("list", []):
                    mid = str(m.get("mail_id"))
                    if mid in seen:
                        continue
                    if since_ts and float(m.get("mail_timestamp") or 0) < since_ts - 90:
                        continue
                    seen.add(mid)
                    full = await self._call(f="fetch_email", email_id=mid)
                    body = _flat(full.get("mail_body")) or ""
                    subject = _flat(full.get("mail_subject")) or ""
                    otp = Otp(subject=subject,
                              sender=_flat(full.get("mail_from")),
                              received_at=time.time())
                    cm = self.code_re.search(body) or self.code_re.search(subject)
                    if cm:
                        otp.code = cm.group(1)
                    lm = self.link_re.search(body)
                    if lm:
                        otp.link = lm.group(0).rstrip(".,)\"'")
                    if otp:
                        log.info("OTP mila (guerrilla) code=%s", otp.code)
                        return otp
            except Exception as e:  # noqa: BLE001
                log.warning("guerrilla poll: %s", e)
            await asyncio.sleep(self.poll)
        log.warning("guerrilla OTP timeout (%ss) for %s", self.timeout, addr)
        return Otp()


# ============================================================== API
def build(cfg):
    provider = (cfg.get("email", {}).get("provider") or "imap").lower()
    if provider in ("tempmail", "mailtm"):
        return TempMailer(cfg)
    if provider in ("guerrilla", "guerrillamail"):
        return GuerrillaMailer(cfg)
    return ImapMailer(cfg)

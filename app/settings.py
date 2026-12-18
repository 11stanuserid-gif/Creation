"""settings.py — DB settings <-> muse Config bridge.

Ek hi jagah se pura system control hota hai:
  admin panel  →  DB settings  →  muse config  →  engine

Env vars sirf first boot pe seed karte hain. Uske baad DB hi truth hai.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from . import db

ROOT = Path(__file__).resolve().parent.parent

# key -> (default, group, label, type, help)
FIELDS: dict[str, tuple[str, str, str, str, str]] = {
    # ---- bot
    "bot_token": ("", "bot", "Telegram bot token", "secret",
                  "BotFather se naya bot banao aur token paste karo"),
    "admin_ids": ("", "bot", "Admin IDs", "text",
                  "Comma separated numeric Telegram IDs (e.g. 123456789,987654321)"),
    "user_panel_enabled": ("0", "bot", "User panel ON/OFF", "bool",
                           "0 = sirf admin use kar sakta hai, 1 = users ko bhi panel dikhega"),
    "brand_name": ("Muse Studio", "bot", "Brand name", "text",
                   "Bot/panel me dikhne wala naam"),
    "panel_password": ("", "bot", "Admin panel password", "secret",
                       "Khaali chhodo to auto-generated password use hoga"),
    "public_url": ("", "bot", "Public URL", "text",
                   "Deploy ke baad jo URL mile (https://xxx.onrender.com) — panel link ke liye"),

    # ---- browser
    "cdp_url": ("", "browser", "Chromium CDP / WS URL", "secret",
                "wss://user:pass@host:9222 — khaali = deploy machine ka local Chromium"),
    "headless": ("1", "browser", "Headless", "bool",
                 "Server pe 1 rakho. Local machine pe 0 (dikhta hai)"),
    "browser_executable": ("", "browser", "Chromium path", "text",
                           "Khaali = playwright ka apna chromium"),
    "stealth": ("1", "browser", "Stealth mode", "bool", "Fingerprint masking"),

    # ---- captcha
    "captcha_enabled": ("1", "captcha", "Captcha solver ON", "bool", ""),
    "captcha_provider": ("coinivo", "captcha", "Provider", "text",
                         "coinivo | 2captcha | capsolver | anticaptcha | yescaptcha"),
    "captcha_base_url": ("", "captcha", "API base URL", "text",
                         "Apna solver endpoint yahan daalo (https://...). Khaali = panel se jo save hoga wahi use hoga"),
    "captcha_api_key": ("", "captcha", "API key", "secret", ""),

    # ---- proxy
    "proxy_list": ("", "proxy", "Proxy list", "textarea",
                   "Ek line = ek proxy (http://user:pass@host:port)"),
    "proxy_api_url": ("", "proxy", "Rotating proxy API", "text",
                      "?session={session}&country={country} placeholders support hain"),
    "proxy_country": ("us", "proxy", "Country", "text", "us / gb / in ..."),

    # ---- mail
    "mail_provider": ("guerrilla", "mail", "Mail provider", "text",
                      "guerrilla | tempmail | imap"),
    "imap_host": ("imap.gmail.com", "mail", "IMAP host", "text", ""),
    "imap_port": ("993", "mail", "IMAP port", "text", ""),
    "imap_user": ("", "mail", "IMAP user", "text", ""),
    "imap_pass": ("", "mail", "IMAP / app password", "secret", ""),
    "mail_domain": ("", "mail", "Catch-all domain", "text",
                    "Apna domain (Cloudflare Email Routing) — sabse reliable"),
    "guerrilla_domains": ("grr.la,guerrillamail.com,pokemail.net,spam4.me",
                          "mail", "Guerrilla domains", "text", ""),

    # ---- target + run
    "target_url": ("https://muse.ai/", "target", "Target URL", "text", ""),
    "run_total": ("10", "run", "Accounts per run", "int", ""),
    "run_parallel": ("1", "run", "Parallel", "int", "1 hi rakho (fingerprint)"),
    "stagger_min": ("60", "run", "Stagger min (s)", "int", ""),
    "stagger_max": ("120", "run", "Stagger max (s)", "int", ""),
    "confirm_attempts": ("4", "run", "Confirm attempts", "int", "429 pe retry"),
    "cooldown_429": ("180", "run", "429 cooldown (s)", "int", ""),
    "mail_wait": ("300", "run", "OTP wait (s)", "int", ""),
}

GROUPS = {
    "bot": "Telegram Bot",
    "browser": "Chromium / Browser",
    "captcha": "Captcha Solver",
    "proxy": "Proxies",
    "mail": "Email / OTP",
    "target": "Target",
    "run": "Run Settings",
}

ENV_SEED = {
    "bot_token": "TG_BOT_TOKEN",
    "admin_ids": "TG_ADMIN_IDS",
    "public_url": "PUBLIC_URL",
    "cdp_url": "BROWSER_CDP_URL",
    "captcha_base_url": "CAPTCHA_BASE_URL",
    "captcha_api_key": "CAPTCHA_API_KEY",
    "imap_user": "IMAP_USER",
    "imap_pass": "IMAP_PASS",
    "mail_domain": "MAIL_DOMAIN",
    "proxy_list": "PROXY_LIST",
    "proxy_api_url": "PROXY_API_URL",
}


def seed_from_env() -> None:
    """Pehli baar chalne pe env vars DB me daal do (agar DB khaali hai)."""
    for key, env in ENV_SEED.items():
        val = os.getenv(env, "").strip()
        if val and not db.sget(key):
            db.sset(key, val)
    # cloud platforms apna URL env me dete hain — panel/bot link khud set ho jaye
    if not db.sget("public_url"):
        auto = _auto_public_url()
        if auto:
            db.sset("public_url", auto)
    # panel password auto-generate
    if not db.sget("panel_password"):
        import secrets

        db.sset("panel_password", os.getenv("PANEL_PASSWORD") or secrets.token_urlsafe(9))


def _auto_public_url() -> str:
    """Render / Railway / Fly / Koyeb / Codespaces apna URL env me dete hain."""
    for env in ("RENDER_EXTERNAL_URL", "PUBLIC_URL", "KOYEB_PUBLIC_DOMAIN",
                "FLY_APP_NAME", "CODESPACE_NAME"):
        v = os.getenv(env, "").strip()
        if v:
            if not v.startswith("http"):
                if env == "KOYEB_PUBLIC_DOMAIN":
                    v = "https://" + v
                elif env == "FLY_APP_NAME":
                    v = f"https://{v}.fly.dev"
                elif env == "CODESPACE_NAME":
                    v = f"https://{v}-8000.app.github.dev"
            return v.rstrip("/")
    dom = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if dom:
        return "https://" + dom.rstrip("/")
    return ""


def get(key: str) -> str:
    default = FIELDS.get(key, ("", "", "", "", ""))[0]
    return db.sget(key, default)


def get_int(key: str, fallback: int = 0) -> int:
    try:
        return int(float(db.sget(key, FIELDS.get(key, ("0",))[0]) or fallback))
    except Exception:  # noqa: BLE001
        return fallback


def get_bool(key: str, fallback: bool = False) -> bool:
    v = db.sget(key, FIELDS.get(key, ("0",))[0]).strip().lower()
    if not v:
        return fallback
    return v in ("1", "true", "yes", "on")


def set_many(values: dict[str, str]) -> None:
    for k, v in values.items():
        if k in FIELDS:
            db.sset(k, str(v).strip())


def admin_id_list() -> list[int]:
    out = []
    for part in get("admin_ids").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.append(int(part))
    return out


def is_admin(user_id: int) -> bool:
    return user_id in admin_id_list()


# ------------------------------------------------------------------ muse config
def build_muse_cfg(*, mode_override: str | None = None):
    """config.yaml load karke DB settings se override karo."""
    from muse.config import Config

    cfg = Config.load(str(ROOT / "config.yaml"), quiet=True)
    d = copy.deepcopy(cfg._data)

    d.setdefault("target", {})["url"] = get("target_url") or "https://muse.ai/"

    b = d.setdefault("browser", {})
    cdp = get("cdp_url")
    b["cdp_url"] = cdp
    b["mode"] = mode_override or ("cdp" if cdp else "local")
    b["headless"] = get_bool("headless", True)
    b["stealth"] = get_bool("stealth", True)
    exe = get("browser_executable")
    if exe:
        b["executable_path"] = exe

    cap = d.setdefault("captcha", {})
    cap["enabled"] = get_bool("captcha_enabled", True)
    cap["provider"] = get("captcha_provider") or "coinivo"
    cap["base_url"] = get("captcha_base_url")
    cap["api_key"] = get("captcha_api_key")

    px = d.setdefault("proxy", {})
    raw_list = get("proxy_list")
    px["list"] = [ln.strip() for ln in raw_list.splitlines() if ln.strip()]
    px["api_url"] = get("proxy_api_url")
    px["country"] = get("proxy_country") or "us"

    em = d.setdefault("email", {})
    em["provider"] = get("mail_provider") or "guerrilla"
    em["imap_host"] = get("imap_host")
    em["imap_port"] = get_int("imap_port", 993)
    em["imap_user"] = get("imap_user")
    em["imap_pass"] = get("imap_pass")
    em["mail_domain"] = get("mail_domain")
    em["wait_timeout"] = get_int("mail_wait", 300)
    em["poll_every"] = 5
    gd = get("guerrilla_domains")
    if gd:
        em["guerrilla_domains"] = [x.strip() for x in gd.split(",") if x.strip()]

    rn = d.setdefault("run", {})
    rn["total"] = get_int("run_total", 10)
    rn["max_parallel"] = max(1, get_int("run_parallel", 1))
    rn["stagger_min"] = get_int("stagger_min", 60)
    rn["stagger_max"] = get_int("stagger_max", 120)
    rn["confirm_attempts"] = get_int("confirm_attempts", 4)
    rn["cooldown_on_429"] = get_int("cooldown_429", 180)

    cfg._data = d
    _warn(d)
    return cfg


def _warn(d: dict) -> None:
    """DB overrides ke baad hi batao kya missing hai (panel se set hua to shor nahi)."""
    cap = d.get("captcha", {})
    if cap.get("enabled") and not cap.get("api_key"):
        print("⚠️  Captcha solver ON hai par API key khaali — panel → Captcha me daalo.")
    em = d.get("email", {})
    if em.get("provider") == "imap" and not (em.get("imap_user") and em.get("imap_pass")):
        print("⚠️  Mail provider = imap hai par IMAP user/password khaali — panel → Email/OTP.")
    if not (d.get("proxy", {}).get("list") or d.get("proxy", {}).get("api_url")):
        print("⚠️  Koi proxy set nahi — direct IP pe flag hone ka risk hai.")


def mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return value[:4] + "•" * 8 + value[-4:]

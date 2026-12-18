"""Config loader — YAML + .env overrides, ek hi jagah se sab kuch."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(key: str, default: str = "") -> str:
    v = os.getenv(key)
    return default if v is None else v.strip()


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Section:
    """Dict ko attribute-access deta hai (cfg.browser.headless)."""

    _data: dict = field(default_factory=dict)

    def __getattr__(self, item: str) -> Any:
        try:
            val = self.__dict__["_data"][item]
        except KeyError as e:
            raise AttributeError(item) from e
        if isinstance(val, dict):
            return Section(val)
        return val

    def get(self, item: str, default: Any = None) -> Any:
        val = self.__dict__["_data"].get(item, default)
        return Section(val) if isinstance(val, dict) else val

    def as_dict(self) -> dict:
        return self.__dict__["_data"]


class Config(Section):
    """Poora config. Env vars YAML ko override karte hain."""

    @classmethod
    def load(cls, path: str | Path | None = None, *, quiet: bool = False) -> "Config":
        cfg_path = Path(path) if path else ROOT / "config.yaml"
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        data = _deep_merge(data, cls._env_overrides())
        obj = cls(data)
        obj._validate(quiet=quiet)
        return obj

    # ---------------------------------------------------------- env
    @staticmethod
    def _env_overrides() -> dict:
        o: dict = {}

        if _env("BROWSER_HEADLESS"):
            o.setdefault("browser", {})["headless"] = _env("BROWSER_HEADLESS").lower() in ("1", "true", "yes")
        if _env("BROWSER_EXECUTABLE"):
            o.setdefault("browser", {})["executable_path"] = _env("BROWSER_EXECUTABLE")
        if _env("BROWSER_PROXY_OVERRIDE"):
            o.setdefault("browser", {})["proxy_override"] = _env("BROWSER_PROXY_OVERRIDE")
        if _env("BROWSER_CDP_URL"):
            o.setdefault("browser", {})["cdp_url"] = _env("BROWSER_CDP_URL")
            o["browser"]["mode"] = "cdp"

        if _env("CAPTCHA_API_KEY"):
            o.setdefault("captcha", {})["api_key"] = _env("CAPTCHA_API_KEY")
        if _env("CAPTCHA_PROVIDER"):
            o.setdefault("captcha", {})["provider"] = _env("CAPTCHA_PROVIDER").lower()
        if _env("CAPTCHA_BASE_URL"):
            o.setdefault("captcha", {})["base_url"] = _env("CAPTCHA_BASE_URL")

        if _env("PROXY_LIST"):
            o.setdefault("proxy", {})["list"] = [
                p.strip() for p in _env("PROXY_LIST").split(",") if p.strip()
            ]
        if _env("PROXY_API_URL"):
            o.setdefault("proxy", {})["api_url"] = _env("PROXY_API_URL")
        if _env("PROXY_COUNTRY"):
            o.setdefault("proxy", {})["country"] = _env("PROXY_COUNTRY")

        if _env("MAIL_PROVIDER"):
            o.setdefault("email", {})["provider"] = _env("MAIL_PROVIDER").lower()
        if _env("GUERRILLA_DOMAINS"):
            o.setdefault("email", {})["guerrilla_domains"] = [
                d.strip() for d in _env("GUERRILLA_DOMAINS").split(",") if d.strip()]
        if _env("EMAIL_ROTATE"):
            o.setdefault("email", {})["rotate_domains"] = (
                _env("EMAIL_ROTATE").lower() in ("1", "true", "yes"))

        imap_user = _env("IMAP_USER")
        if imap_user:
            o.setdefault("email", {})["imap_user"] = imap_user
            # provider sirf tab force karo jab explicitly set na ho
            if not _env("MAIL_PROVIDER"):
                o["email"]["provider"] = "imap"
        if _env("IMAP_PASS"):
            o.setdefault("email", {})["imap_pass"] = _env("IMAP_PASS")
        if _env("IMAP_HOST"):
            o.setdefault("email", {})["imap_host"] = _env("IMAP_HOST")
        if _env("IMAP_PORT"):
            o.setdefault("email", {})["imap_port"] = int(_env("IMAP_PORT"))
        if _env("MAIL_ADDRESS_MODE"):
            o.setdefault("email", {})["address_mode"] = _env("MAIL_ADDRESS_MODE").lower()
        if _env("MAIL_DOMAIN"):
            o.setdefault("email", {})["mail_domain"] = _env("MAIL_DOMAIN")
        if _env("MAIL_API_BASE"):
            o.setdefault("email", {})["api_base"] = _env("MAIL_API_BASE")
            if not _env("MAIL_DOMAIN"):
                o["email"]["provider"] = "tempmail"

        if _env("TARGET_URL"):
            o.setdefault("target", {})["url"] = _env("TARGET_URL")

        return o

    # ------------------------------------------------------ validate
    def _validate(self, *, quiet: bool = False) -> None:
        d = self.as_dict()
        b = d.setdefault("browser", {})
        if b.get("mode") == "cdp" and not b.get("cdp_url"):
            if b.get("fallback_local", True):
                b["mode"] = "local"
            else:
                raise SystemExit(
                    "❌ BROWSER_CDP_URL khaali hai aur fallback_local=false hai.\n"
                    "   .env me daalo ya config.yaml me browser.fallback_local: true karo."
                )

        c = d.setdefault("captcha", {})
        if c.get("enabled", True) and not c.get("api_key") and not d.get("run", {}).get("dry_run"):
            c["enabled"] = False
            if not quiet:
                print("⚠️  CAPTCHA_API_KEY nahi mila — captcha auto-solve off. "
                      "Manual mode me challenge aaye to script ruk jayegi.")

        e = d.setdefault("email", {})
        if e.get("provider") == "imap" and not (e.get("imap_user") and e.get("imap_pass")):
            e["_missing_creds"] = True
            if not quiet:
                print("⚠️  IMAP_USER / IMAP_PASS missing — run se pehle .env me daalo "
                      "(Gmail → App Passwords, 16-char).")
        if e.get("provider") == "imap" and not e.get("mail_domain") and not quiet:
            print("⚠️  MAIL_DOMAIN missing — catch-all domain set karo.")

        self.__dict__["_data"] = d

    def require_run_config(self) -> None:
        """Sirf actual registration chalane se pehle call hota hai."""
        e = self.get("email", {})
        if e.get("provider") == "imap" and not (e.get("imap_user") and e.get("imap_pass")):
            raise SystemExit(
                "❌ IMAP_USER / IMAP_PASS missing hai.\n"
                "   Gmail -> App Passwords se 16-char password banao, phir .env me daalo."
            )

    # -------------------------------------------------------- helpers
    @property
    def root(self) -> Path:
        return ROOT

    def path(self, *parts: str) -> Path:
        p = ROOT.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


def load(path: str | Path | None = None) -> Config:
    return Config.load(path)

#!/usr/bin/env python3
"""phone_confirm.py — phone signup + user-supplied SMS code, ek hi run me.

    phone daalo -> Continue -> OTP screen
    -> user ka diya code type -> Confirm
    -> password / birthday / profile / waitlist

Agar code reject ho jaye to naya "Resend code" click karke
data/sms_code.txt ka intezaar karta hai (--wait-new).

Usage:
    xvfb-run -a .venv/bin/python scripts/phone_confirm.py \
        --phone "+1XXXXXXXXXX" --code 000000 --proxy-index 0
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from muse.browser import BrowserFactory  # noqa: E402
from muse.config import Config          # noqa: E402

DATA = ROOT / "data"
OUT = ROOT / "screens" / "phone_live"
OUT.mkdir(parents=True, exist_ok=True)
DATA.mkdir(exist_ok=True)

STATUS = DATA / "phone_confirm_status.json"
CODE_FILE = DATA / "sms_code.txt"

PHONE_SELECTORS = [
    "input[placeholder='Mobile number or email']",
    "input[autocomplete='username webauthn']",
    "input[autocomplete='username']",
    "input[type='tel']",
    "input[name='email']",
    "input[type='text']",
]
OTP_SELECTORS = [
    "input[autocomplete='one-time-code']",
    "input[inputmode='numeric']",
    "input[name='code']",
    "input[type='text']",
]
PASS_SELECTORS = [
    "input[type='password']",
    "input[autocomplete='current-password']",
    "input[autocomplete='new-password']",
]
FIRST_SELECTORS = [
    "input[name='firstName']", "input[name='first_name']",
    "input[autocomplete='given-name']",
    "input[placeholder*='First' i]",
]
LAST_SELECTORS = [
    "input[name='lastName']", "input[name='last_name']",
    "input[autocomplete='family-name']",
    "input[placeholder*='Last' i]",
]


def set_status(**kw) -> None:
    kw["ts"] = time.time()
    kw["iso"] = time.strftime("%H:%M:%S")
    try:
        STATUS.write_text(json.dumps(kw, ensure_ascii=False, indent=1))
    except Exception:  # noqa: BLE001
        pass
    print(f"[{kw['iso']}] {kw.get('stage','')} :: {kw.get('note','')}", flush=True)


async def body(page) -> str:
    try:
        return (await page.evaluate(
            "() => document.body ? document.body.innerText : ''")) or ""
    except Exception:  # noqa: BLE001
        return ""


async def snap(page, tag: str) -> str:
    p = OUT / f"{tag}.png"
    try:
        await page.screenshot(path=str(p))
    except Exception:  # noqa: BLE001
        pass
    return f"screens/phone_live/{tag}.png"


def detect(text: str) -> str:
    t = text.lower()
    if "enter the" in t and "6-digit code" in t:
        return "otp"
    if "verification code" in t or "enter your code" in t:
        return "otp"
    if "password" in t and ("enter your password" in t or "password (required)" in t
                            or "create a password" in t):
        return "password"
    if "birthday" in t or "date of birth" in t:
        return "birthday"
    if "first name" in t:
        return "profile"
    if "waitlist" in t or "wait list" in t or "you're in" in t:
        return "waitlist"
    if "mobile number or email" in t:
        return "home"
    if any(k in t for k in ("new chat", "start a chat", "your chats", "log out", "sign out")):
        return "logged_in"
    if "confirm your meta account" in t or "authentication method" in t:
        return "existing_account"
    if "confirm your age" in t or "credit card" in t:
        return "agecheck"
    if any(k in t for k in ("code you entered is incorrect", "incorrect code",
                            "wrong code", "code is invalid", "invalid code",
                            "try again", "didn't work", "did not work")):
        return "bad_code"
    return "unknown"


async def first_visible(page, sels: list[str], timeout: int = 2500):
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=timeout):
                return loc
        except Exception:  # noqa: BLE001
            continue
    return None


async def type_into(page, sels: list[str], value: str, timeout: int = 3000) -> bool:
    loc = await first_visible(page, sels, timeout)
    if not loc:
        return False
    try:
        await loc.click()
    except Exception:  # noqa: BLE001
        pass
    try:
        await loc.fill("")
    except Exception:  # noqa: BLE001
        pass
    await page.keyboard.type(value, delay=random.randint(45, 110))
    await page.wait_for_timeout(random.randint(350, 700))
    try:
        got = (await loc.input_value()).strip()
        if got != value.strip():
            await loc.fill(value)
            await page.wait_for_timeout(300)
            return (await loc.input_value()).strip() == value.strip()
        return True
    except Exception:  # noqa: BLE001
        return True


async def click_text(page, texts: list[str], timeout: int = 2200) -> bool:
    for t in texts:
        for sel in (f"button:has-text('{t}')", f"[role=button]:has-text('{t}')",
                    f"div[role=button]:has-text('{t}')"):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=timeout) and await loc.is_enabled():
                    await loc.click()
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


async def wait_new_code(wait_s: int, seen: str) -> str:
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            cur = CODE_FILE.read_text().strip() if CODE_FILE.exists() else ""
        except Exception:  # noqa: BLE001
            cur = ""
        if cur and cur != seen:
            m = re.search(r"\d{4,8}", cur)
            if m:
                return m.group(0)
        await asyncio.sleep(2)
    return ""


async def fill_birthday(page) -> None:
    try:
        selects = await page.locator("select").all()
        vals = ["March", "15", "1996"]
        for i, s in enumerate(selects[:3]):
            try:
                opts = await s.locator("option").all_inner_texts()
                v = vals[i]
                pick = next((o for o in opts if o.strip().lower() == v.lower()), None)
                if pick is None and v.isdigit():
                    pick = next((o for o in opts if o.strip() == v), None)
                if pick:
                    await s.select_option(label=pick)
            except Exception:  # noqa: BLE001
                continue
        if not selects:
            inputs = await page.locator("input").all()
            for i, inp in enumerate(inputs[:3]):
                try:
                    await inp.fill(["03", "15", "1996"][i])
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        pass


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", required=True)
    ap.add_argument("--code", default="")
    ap.add_argument("--proxy-index", type=int, default=0)
    ap.add_argument("--proxy", default="")
    ap.add_argument("--no-proxy", action="store_true")
    ap.add_argument("--wait-new", type=int, default=0,
                    help="code reject hone par naye code ka kitna wait (sec)")
    ap.add_argument("--tag", default="pc")
    args = ap.parse_args()

    cfg = Config.load()
    from muse import logger as _lg
    _lg.setup("INFO", ROOT / "logs")
    cfg._data.setdefault("browser", {})["mode"] = "local"
    cfg._data["browser"]["headless"] = False
    cfg._data["browser"]["executable_path"] = cfg._data["browser"].get(
        "executable_path") or "/usr/local/bin/chromium"

    proxy_url = args.proxy
    if not proxy_url and not args.no_proxy:
        raw = os.environ.get("PROXY_LIST", "")
        if not raw:
            for line in (ROOT / ".env").read_text().splitlines():
                if line.startswith("PROXY_LIST="):
                    raw = line.split("=", 1)[1].strip()
                    break
        items = [x.strip() for x in raw.split(",") if x.strip()]
        if items:
            proxy_url = items[args.proxy_index % len(items)]

    set_status(stage="boot", note=f"phone={args.phone} proxy={bool(proxy_url)} code={args.code}")
    factory = BrowserFactory(cfg)
    await factory.start()
    sess = None
    result = {"ok": False, "phone": args.phone, "stage": "", "stages": []}
    try:
        sess = await factory.new_session(proxy_url=proxy_url)
        page = sess.page
        netlog = []
        async def _on_req(r):
            try:
                u = r.url
                if "muse.ai" in u and r.method == "POST":
                    pd = r.post_data or ""
                    netlog.append(("REQ", r.method, u, pd[:800]))
                    print(f"[net-req] {u} :: {pd[:400]}", flush=True)
            except Exception:
                pass
        async def _on_resp(r):
            try:
                u = r.url
                if "muse.ai" in u and ("auth" in u or "access" in u or "hatch" in u or "admission" in u):
                    t = ""
                    try:
                        t = await r.text()
                    except Exception:
                        pass
                    print(f"[net-resp] {r.status} {u} :: {t[:300]}", flush=True)
            except Exception:
                pass
        page.on("request", lambda r: asyncio.create_task(_on_req(r)))
        page.on("response", lambda r: asyncio.create_task(_on_resp(r)))
        set_status(stage="loading", note="muse.ai khul raha hai")
        await page.goto("https://muse.ai/", wait_until="domcontentloaded", timeout=90_000)
        await page.wait_for_timeout(3500)
        await snap(page, f"{args.tag}_00_home")

        ok = await type_into(page, PHONE_SELECTORS, args.phone)
        set_status(stage="typed", note=f"phone typed={ok}")
        await page.wait_for_timeout(random.randint(500, 1000))
        await click_text(page, ["Continue"])
        await page.wait_for_timeout(4500)

        txt = await body(page)
        stage = detect(txt)
        await snap(page, f"{args.tag}_01_after_phone")
        set_status(stage=stage, note=txt[:200].replace("\n", " | "))
        result["stages"].append(stage)

        if stage == "existing_account":
            result["stage"] = "existing_account"
            result["note"] = "is number pe login screen (account pehle se hai)"
            return 6

        if stage != "otp":
            result["stage"] = f"unexpected:{stage}"
            result["note"] = txt[:300]
            return 5

        # ---- code ----
        code = args.code.strip()
        if not code:
            set_status(stage="need_code", note="code nahi diya")
            return 7

        ok = await type_into(page, OTP_SELECTORS, code)
        set_status(stage="code_typed", note=f"typed={ok} code={code}")
        await page.wait_for_timeout(700)
        await click_text(page, ["Confirm", "Next", "Verify", "Continue"])
        await page.wait_for_timeout(7000)

        txt = await body(page)
        stage = detect(txt)
        await snap(page, f"{args.tag}_02_after_code")
        set_status(stage=stage, note=txt[:250].replace("\n", " | "))
        result["stages"].append(stage)

        if stage in ("otp", "bad_code") and args.wait_new:
            # resend + naya code file se
            await click_text(page, ["Resend code", "Resend"])
            set_status(stage="need_new_code", note="naye SMS code ka intezaar")
            new_code = await wait_new_code(args.wait_new, CODE_FILE.read_text().strip()
                                          if CODE_FILE.exists() else "")
            if new_code:
                await type_into(page, OTP_SELECTORS, new_code)
                await click_text(page, ["Confirm", "Next", "Verify", "Continue"])
                await page.wait_for_timeout(7000)
                txt = await body(page)
                stage = detect(txt)
                await snap(page, f"{args.tag}_03_after_newcode")
                set_status(stage=stage, note=txt[:250].replace("\n", " | "))
                result["stages"].append(stage)

        # ---- password / birthday / profile loop ----
        password = "Muse!%dAa9" % random.randint(10000, 99999)
        for step in range(10):
            if stage in ("waitlist", "logged_in"):
                break
            if stage == "password":
                await type_into(page, PASS_SELECTORS, password)
                await click_text(page, ["Next", "Continue", "Create account", "Submit"])
            elif stage == "birthday":
                await fill_birthday(page)
                try:
                    vals = await page.evaluate("""() => Array.from(document.querySelectorAll('select')).map(s => s.name + '=' + s.value)""")
                    print("[birthday-selects]", vals, flush=True)
                    ivals = await page.evaluate("""() => Array.from(document.querySelectorAll('input')).map(i => (i.name||i.placeholder||i.type) + '=' + i.value)""")
                    print("[birthday-inputs]", ivals, flush=True)
                except Exception as e:
                    print("[birthday-read-err]", repr(e)[:120], flush=True)
                await snap(page, f"{args.tag}_bday_filled")
                okc = await click_text(page, ["Confirm", "Next", "Continue", "Done", "Submit"])
                print("[birthday-click]", okc, flush=True)
            elif stage == "profile":
                await type_into(page, FIRST_SELECTORS, random.choice(
                    ["Aarav", "Rohan", "Vikram", "Kabir", "Arjun", "Neel"]))
                await type_into(page, LAST_SELECTORS, random.choice(
                    ["Sharma", "Patel", "Verma", "Singh", "Nair", "Kapoor"]))
                await click_text(page, ["Next", "Continue", "Done", "Submit"])
            elif stage in ("agecheck",):
                set_status(stage="agecheck", note="Meta ne age verification maangi (IP flag)")
                result["stage"] = "agecheck"
                return 9
            elif stage in ("bad_code",):
                set_status(stage="bad_code", note=txt[:200].replace("\n", " | "))
                result["stage"] = "bad_code"
                return 4
            await page.wait_for_timeout(5000)
            txt = await body(page)
            stage = detect(txt)
            await snap(page, f"{args.tag}_step{step:02d}_{stage}")
            set_status(stage=stage, note=txt[:250].replace("\n", " | "))
            result["stages"].append(stage)

        st = ROOT / "accounts" / f"{re.sub(r'[^0-9+]', '', args.phone)}.json"
        st.parent.mkdir(exist_ok=True)
        try:
            await sess.context.storage_state(path=str(st))
        except Exception:  # noqa: BLE001
            pass
        txt = await body(page)
        result.update(ok=stage in ("waitlist", "logged_in"), stage=stage,
                      url=page.url, text=txt[:1500], state=str(st),
                      password=password, proxy=bool(proxy_url), code=code)
        set_status(stage=stage, note=f"DONE ok={result['ok']}")
        (DATA / f"pconfirm_{re.sub(r'[^0-9+]','',args.phone)}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=1))
        print("[result]", json.dumps({k: v for k, v in result.items() if k != "text"},
                                     ensure_ascii=False), flush=True)
        return 0 if result["ok"] else 11
    except Exception as e:  # noqa: BLE001
        set_status(stage="exception", note=repr(e)[:200])
        result["stage"] = "exception"
        result["error"] = repr(e)[:400]
        return 12
    finally:
        try:
            if sess:
                await sess.close()
        except Exception:  # noqa: BLE001
            pass
        await factory.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

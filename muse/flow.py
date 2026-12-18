"""flow.py — muse.ai signup ka poora live flow (verified DOM, Dec-2026).

Steps:
  1. home kholo
  2. email field me address daalo → Continue
  3. "Enter your code to sign up" screen aaye
  4. mail se code uthao (wait_for)
  5. code type karo → Confirm
  6. Confirm pe POST /api/auth/native/confirm-otp jata hai.
     Rate limit hone pe 429 "Too Many Requests" aata hai — us case me
     cooldown karke "Resend code" se naya code lo aur dobara try karo.
  7. success: logged-in UI. storage_state save.

Isliye 429 ek normal rasta hai, fail nahi.
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import logger

log = logger.get("flow")

EMAIL_SELECTORS = [
    "input[placeholder='Mobile number or email']",
    "input[autocomplete='username webauthn']",
    "input[autocomplete='username']",
    "input[name='email']",
    "input[type='email']",
    "input[type='text']",
]
OTP_SELECTORS = [
    "input[autocomplete='one-time-code']",
    "input[inputmode='numeric']",
    "input[name='code']",
]
CONFIRM_TEXTS = ["Confirm", "Next", "Verify", "Continue"]
RESEND_TEXTS = ["Resend code", "Resend"]

SUCCESS_HINTS = [
    "new chat", "sign out", "log out", "upgrade", "start a chat",
    "your chats", "settings", "ask anything", "type a message",
]

CONFIRM_ENDPOINT = "/api/auth/native/confirm-otp"
REGISTER_ENDPOINT = "/api/auth/native/register-completion"


@dataclass
class FlowResult:
    ok: bool = False
    email: str = ""
    code: str = ""
    state: str = ""
    attempts: int = 0
    rate_limited: int = 0
    note: str = ""
    screens: list[str] = field(default_factory=list)


async def _vis(page, sel: str, timeout: int = 1500):
    try:
        loc = page.locator(sel).first
        if await loc.is_visible(timeout=timeout):
            return loc
    except Exception:  # noqa: BLE001
        pass
    return None


async def _text(page) -> str:
    try:
        return (await page.evaluate(
            "() => document.body ? document.body.innerText : ''")) or ""
    except Exception:  # noqa: BLE001
        return ""


async def _shot(page, prefix: str, tag: str, shots: list[str]) -> str:
    p = f"{prefix}_{tag}.png"
    try:
        await page.screenshot(path=p)
        shots.append(p)
    except Exception:  # noqa: BLE001
        pass
    return p


async def _dump(page, prefix: str, tag: str, shots: list[str]) -> str:
    """DOM snapshot (json) — stage samajhne ke liye."""
    p = f"{prefix}_{tag}.json"
    try:
        data = await page.evaluate(r"""
        () => {
          const q = (s) => Array.from(document.querySelectorAll(s));
          return {
            url: location.href,
            text: (document.body ? document.body.innerText : '').slice(0, 1500),
            inputs: q('input').map(e => ({type:e.type,name:e.name,id:e.id,
                     ph:e.placeholder,ac:e.getAttribute('autocomplete')})),
            buttons: q('button,[role=button]').map(e => ({
                     txt:(e.innerText||'').trim().slice(0,40), dis:e.disabled}))
                     .filter(b => b.txt),
            iframes: q('iframe').map(e => ({src:(e.src||'').slice(0,200),
                     title:e.title, id:e.id})),
            captcha: q('[data-sitekey],[class*=turnstile],[class*=hcaptcha],'
                     + '[class*=g-recaptcha],[id*=captcha],[class*=arkose]').map(
                     e => ({tag:e.tagName, cls:(e.className||'').toString().slice(0,120),
                            key:e.getAttribute('data-sitekey')})),
          };
        }
        """)
        Path(p).write_text(__import__("json").dumps(data, ensure_ascii=False, indent=1))
        shots.append(p)
    except Exception:  # noqa: BLE001
        pass
    return p


HUMAN_HINT = "confirm you're human"


async def _handle_human(page, prefix: str, shots: list[str]) -> bool:
    """'Confirm you're human' gate: Continue dabao aur aage ka challenge dekho."""
    await _shot(page, prefix, "human1", shots)
    await _dump(page, prefix, "human1", shots)

    clicked = False
    for sel in ["button:has-text('Continue')",
                "div[role=button]:has-text('Continue')",
                "a:has-text('Continue')",
                "button[type='submit']"]:
        b = await _vis(page, sel, 1500)
        if not b:
            continue
        try:
            await b.click(timeout=8_000)
            log.info("[human] Continue clicked")
            clicked = True
            break
        except Exception:  # noqa: BLE001
            continue

    await page.wait_for_timeout(5_000)
    await _shot(page, prefix, "human2", shots)
    await _dump(page, prefix, "human2", shots)
    return clicked


async def _enter_code(page, otp_box, code: str) -> bool:
    """6-digit code daalo aur verify karo ki React ne accept kiya."""
    for attempt in range(3):
        try:
            await otp_box.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
        except Exception:  # noqa: BLE001
            pass
        await page.wait_for_timeout(300 + attempt * 400)
        await page.keyboard.type(code, delay=150 + attempt * 60)
        await page.wait_for_timeout(900)
        try:
            val = (await otp_box.input_value()) or ""
        except Exception:  # noqa: BLE001
            val = ""
        if code in val:
            return True
        # fallback 1: fill()
        try:
            await otp_box.fill(code)
            await page.wait_for_timeout(600)
            val = (await otp_box.input_value()) or ""
            if code in val:
                return True
        except Exception:  # noqa: BLE001
            pass
        # fallback 2: digits ek ek karke
        try:
            await otp_box.click()
            for ch in code:
                await page.keyboard.press(ch)
                await page.wait_for_timeout(120)
            await page.wait_for_timeout(700)
            val = (await otp_box.input_value()) or ""
            if code in val:
                return True
        except Exception:  # noqa: BLE001
            pass
        log.warning("code input verify fail (val=%r) attempt %s", val[:12], attempt + 1)
    return False


async def _logged_in(page, cfg) -> bool:
    t = (await _text(page)).lower()
    if "enter your code" in t:
        return False
    return any(h in t for h in SUCCESS_HINTS)


BIRTHDAY_HINT = "birthday"
CREATING_HINTS = ["creating account", "creating your account"]

# LIVE: OTP ke baad "Finish creating your account" screen aati hai —
# First name + Last name + Birthday (Month/Day/Year) + submit.
PROFILE_HINTS = ["finish creating your account"]
FIRST_NAMES = ["Aarav", "Rohan", "Kabir", "Vikram", "Arjun", "Dev", "Nikhil",
                "Rahul", "Aditya", "Siddharth", "Karan", "Manish"]
LAST_NAMES = ["Sharma", "Patel", "Verma", "Kapoor", "Reddy", "Nair", "Iyer",
              "Mehta", "Chopra", "Bhat", "Desai", "Kulkarni"]


async def _fill_profile(page, shot_prefix: str = "screens/profile",
                        shots: list[str] | None = None) -> bool:
    """'Finish creating your account': naam + birthday bharo, submit karo."""
    shots = shots if shots is not None else []
    first = random.choice(FIRST_NAMES)
    last = random.choice(LAST_NAMES)

    async def _fill(sels: list[str], value: str) -> bool:
        for sel in sels:
            try:
                loc = page.locator(sel).first
                if not await loc.is_visible(timeout=2_500):
                    continue
                await loc.click(timeout=8_000)
                try:
                    await loc.fill("")
                except Exception:  # noqa: BLE001
                    pass
                await page.keyboard.type(value, delay=random.randint(60, 120))
                await page.wait_for_timeout(400)
                got = (await loc.input_value()) or ""
                if got.strip() == value:
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    ok_first = await _fill([
        "input[autocomplete='given-name']",
        "input[name='first_name']",
        "input[aria-label*='First name' i]",
    ], first)
    ok_last = await _fill([
        "input[autocomplete='family-name']",
        "input[name='last_name']",
        "input[aria-label*='Last name' i]",
    ], last)
    log.info("[profile] name %s %s -> %s/%s", first, last, ok_first, ok_last)

    # birthday dropdowns (button[aria-label='Month'] + listbox)
    for label, val in (("Month", MONTH_NAMES[random.randint(0, 11)]),
                       ("Day", str(random.randint(1, 28))),
                       ("Year", str(random.randint(1986, 2001)))):
        got = await _pick_combo(page, label, val)
        if not got:
            # select fallback
            sel = {"Month": "select[autocomplete='bday-month']",
                   "Day": "select[autocomplete='bday-day']",
                   "Year": "select[autocomplete='bday-year']"}[label]
            num = {"Month": MONTH_NAMES.index(val) + 1, "Day": int(val),
                   "Year": int(val)}[label]
            got = await _set_select(page, sel, num)
        log.info("[profile] %s=%s -> %s", label, val, got)
        await page.wait_for_timeout(random.randint(400, 900))

    await _shot(page, shot_prefix, "profile_filled", shots)

    # submit
    for sel in ("button[type='submit']", "button:has-text('Continue')",
                "button:has-text('Next')", "button:has-text('Create')"):
        try:
            b = page.locator(sel).first
            if await b.is_visible(timeout=1_800) and await b.is_enabled():
                await b.click(timeout=8_000)
                log.info("[profile] submit clicked (%s)", sel)
                break
        except Exception:  # noqa: BLE001
            continue
    await page.wait_for_timeout(4_000)
    return ok_first or ok_last

# adult age (18+); Meta 13+ allow karta hai par hum adult accounts banate hain
BIRTH_YEARS = list(range(1985, 2003))
BIRTH_MONTHS = list(range(1, 13))
BIRTH_DAYS = list(range(1, 29))


async def _type_code(page, otp_box, code: str) -> bool:
    """Code type karo. Meta 6th digit pe khud submit karta hai, isliye value
    verify fail hona normal hai — page state se decide karo."""
    for attempt in range(3):
        try:
            await otp_box.click(timeout=8_000)
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
        except Exception:  # noqa: BLE001
            pass
        await page.wait_for_timeout(250 + attempt * 300)
        try:
            await page.keyboard.type(code, delay=120 + attempt * 40)
        except Exception:  # noqa: BLE001
            pass
        await page.wait_for_timeout(2_500)
        # page aage badh gaya? (birthday ya logged in) -> done
        txt = (await _text(page)).lower()
        if BIRTHDAY_HINT in txt or any(h in txt for h in SUCCESS_HINTS):
            return True
        try:
            val = (await otp_box.input_value(timeout=3_000)) or ""
        except Exception:  # noqa: BLE001
            return True  # box hi gayab = aage badh gaya
        if code in val:
            return True
        log.warning("code type retry %s (val=%r)", attempt + 1, val[:8])
    return False


JS_SET_SELECT = """([sel, val]) => {
  const el = document.querySelector(sel);
  if (!el) return 'no-el';
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLSelectElement.prototype, 'value').set;
  setter.call(el, String(val));
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return el.value;
}"""


async def _set_select(page, sel: str, val: int) -> bool:
    """Select ko 3 tarike se set karo aur value verify karo."""
    # 1. playwright select_option
    try:
        await page.select_option(sel, value=str(val), timeout=8_000)
        got = await page.eval_on_selector(sel, "el => el.value")
        if str(got) == str(val):
            return True
    except Exception:  # noqa: BLE001
        pass
    # 2. JS native setter + events (React controlled inputs ke liye)
    try:
        got = await page.evaluate(JS_SET_SELECT, [sel, str(val)])
        if str(got) == str(val):
            return True
    except Exception:  # noqa: BLE001
        pass
    # 3. label se
    try:
        await page.select_option(sel, label=str(val), timeout=5_000)
        got = await page.eval_on_selector(sel, "el => el.value")
        return str(got) == str(val)
    except Exception:  # noqa: BLE001
        return False


MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]


async def _pick_combo(page, label: str, value: str) -> bool:
    """Insaan ki tarah: combobox click -> listbox option click."""
    combo = None
    for sel in (f"[role=combobox][aria-label='{label}']",
                f"[role=combobox][aria-label*='{label}' i]",
                f"button[aria-label='{label}']"):
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=1500):
                combo = loc
                break
        except Exception:  # noqa: BLE001
            continue
    if combo is None:
        return False
    try:
        await combo.click(timeout=8_000)
        await page.wait_for_timeout(random.randint(700, 1_400))
        opt = page.get_by_role("option", name=value, exact=True).first
        await opt.click(timeout=8_000)
        await page.wait_for_timeout(random.randint(500, 1_100))
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("combo %s=%s fail: %s", label, value, repr(e)[:80])
        try:
            await page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return False


async def _fill_birthday(page) -> bool:
    """Month / Day / Year bharna — pehle asli UI (combobox), phir select fallback.
    LIVE: teeno set hote hi form khud submit hota hai."""
    month_idx = random.choice(BIRTH_MONTHS)
    day = random.choice(BIRTH_DAYS)
    year = random.choice(BIRTH_YEARS)

    ui = 0
    for label, val in (("Month", MONTH_NAMES[month_idx - 1]),
                       ("Day", str(day)),
                       ("Year", str(year))):
        ok = await _pick_combo(page, label, val)
        log.info("[birthday-ui] %s=%s -> %s", label, val, ok)
        if ok:
            ui += 1

    if ui < 3:
        # fallback: hidden select ko direct set karo
        pairs = [("select[autocomplete='bday-month']", str(month_idx)),
                 ("select[autocomplete='bday-day']", str(day)),
                 ("select[autocomplete='bday-year']", str(year))]
        for sel, val in pairs:
            done = await _set_select(page, sel, val)
            log.info("[birthday-sel] %s=%s -> %s", sel.split("'")[1], val, done)
            if done:
                ui = max(ui, 1) if ui else 0
            await page.wait_for_timeout(random.randint(400, 800))

    # form apne aap submit hota hai — slow proxy pe 30s tak lag sakta hai.
    waited = 0.0
    clicked = False
    while waited < 45:
        txt = (await _text(page)).lower()
        if any(h in txt for h in CREATING_HINTS):
            log.info("[birthday] auto-submit hua (%.1fs)", waited)
            return True
        if "auth.meta.com" in page.url:
            log.info("[birthday] OIDC redirect (%.1fs)", waited)
            return True
        if BIRTHDAY_HINT not in txt:
            log.info("[birthday] screen badal gayi (%.1fs)", waited)
            return True
        if waited >= 20 and not clicked:
            clicked = True
            for name in ("Confirm", "Continue", "Next"):
                b = await _vis(page, f"button:has-text('{name}')", 1_000)
                if not b:
                    continue
                try:
                    if await b.is_enabled():
                        await b.click(timeout=8_000)
                        log.info("[birthday] %s clicked (manual)", name)
                        break
                except Exception:  # noqa: BLE001
                    continue
        await page.wait_for_timeout(1_000)
        waited += 1.0
    await _shot(page, "screens/bday", "stuck", [])
    return ui >= 3


ACCESS_HINTS = ["waitlist", "you're on the list", "you are on the list",
                "disclosure", "get started", "finish setting up"]


async def _walk_onboarding(page, shot_prefix: str, shots: list[str]) -> None:
    """Account banne ke baad /access onboarding (disclosure -> waitlist) walk karo."""
    for i in range(8):
        url = page.url
        low = (await _text(page)).lower()
        if "muse.ai/access" not in url and not any(h in low for h in ACCESS_HINTS):
            return
        await _shot(page, shot_prefix, f"onboard{i}", shots)
        clicked = False
        for name in ("Continue", "Get started", "Agree", "I agree", "Accept",
                     "Next", "Done", "Join waitlist", "OK"):
            b = await _vis(page, f"button:has-text('{name}')", 900)
            if b:
                try:
                    if await b.is_enabled():
                        await b.click(timeout=6_000)
                        clicked = True
                        log.info("[onboard] %s clicked", name)
                        break
                except Exception:  # noqa: BLE001
                    continue
        if not clicked:
            return
        await page.wait_for_timeout(2_500)


async def _advance_to_login(page, cfg, shot_prefix: str, shots: list[str],
                            max_wait: int = 300, flags: dict | None = None) -> str:
    """OTP ke baad ke stages khud handle karo: birthday -> creating -> login.

    Returns: 'loggedin' | 'birthday' | 'otp' | 'unknown'
    """
    deadline = time.time() + max_wait
    birthday_done = False
    profile_done = False
    seen_birthday = False
    welcome_hits = 0
    human_tries = 0
    while time.time() < deadline:
        await page.wait_for_timeout(1_500)
        txt = await _text(page)
        low = txt.lower()
        url = page.url

        if await _logged_in(page, cfg):
            return "loggedin"

        # register-completion 200 mil gaya + /access onboarding pe pahunche
        # = account ban chuka hai (waitlist screen). Isko success maano.
        if flags and flags.get("register_ok") and (
                "/access" in url or "onboarding" in url
                or any(h in low for h in ACCESS_HINTS)):
            return "created"

        # "Finish creating your account" — profile (naam + birthday) ek hi screen.
        # BIRTHDAY_HINT se PEHLE check karo (warna galat branch pakdi jayegi).
        if any(h in low for h in PROFILE_HINTS):
            if not profile_done:
                await _shot(page, shot_prefix, "profile", shots)
                await _fill_profile(page, shot_prefix, shots)
                profile_done = True
                await page.wait_for_timeout(3_000)
                continue
            await page.wait_for_timeout(2_500)
            continue

        if HUMAN_HINT in low:
            human_tries += 1
            if human_tries > 3:
                log.warning("[human] gate bar-bar aa raha hai — IP flagged")
                await _shot(page, shot_prefix, "humanfail", shots)
                return "human"
            log.warning("[human] human-check gate (try %s)", human_tries)
            await _handle_human(page, shot_prefix, shots)
            continue

        if BIRTHDAY_HINT in low:
            seen_birthday = True
            if not birthday_done:
                await _shot(page, shot_prefix, "birthday", shots)
                if await _fill_birthday(page):
                    birthday_done = True
                    await page.wait_for_timeout(2_000)
                    continue
            # already bhara hua, submit ka intezaar
            await page.wait_for_timeout(2_000)
            continue

        if any(h in low for h in CREATING_HINTS) or "auth.meta.com" in url:
            # account ban raha hai / OIDC redirect chal raha hai
            await page.wait_for_timeout(2_500)
            continue

        if "enter your code" in low:
            if birthday_done or seen_birthday:
                return "birthday"
            return "otp"

        # Meta ne age verification (credit card) maang li = ye IP flagged hai
        if "confirm your age" in low or "verify your age" in low:
            await _shot(page, shot_prefix, "agecheck", shots)
            log.warning("[age] Meta ne age verification maangi — proxy rotate karo")
            return "age_check"

        # signup ke baad wapas "Welcome to Muse" = session nahi bana
        if "welcome to muse" in low and "use mobile number or email" in low:
            welcome_hits += 1
            if welcome_hits >= 2:
                return "welcome_back"

    txt = (await _text(page)).lower()
    if BIRTHDAY_HINT in txt:
        return "birthday"
    if "enter your code" in txt:
        return "otp"
    if await _logged_in(page, cfg):
        return "loggedin"
    await _shot(page, shot_prefix, "stuck", shots)
    return "unknown"


async def signup_once(cfg, factory, mailer, email: str = "",
                      max_attempts: int = 4,
                      cooldown: int = 180,
                      shot_prefix: str = "screens/flow",
                      proxy_url: str = "",
                      dry_run: bool = False) -> FlowResult:
    """Ek account banao. 429 aaye to cooldown + resend karke retry."""
    res = FlowResult(email=email)

    session = None
    stop_chain = None
    try:
        # Sandbox: Chromium direct TCP nahi kar sakta, isliye upstream proxy ko
        # local chain-proxy ke through dikhato (gateway -> proxy -> site).
        # proxy_url raw hi rakho — browser factory khud chain karta hai
        if proxy_url:
            log.info("account proxy → %s", proxy_url.split("@")[-1])
        session = await factory.new_session(proxy_url)
        page = session.page

        # ---- confirm endpoint ka status pakadne ke liye
        state = {"status": 0, "detail": "", "retry_after": 0,
                 "register_ok": False}

        def on_resp(r):
            if REGISTER_ENDPOINT in r.url and 200 <= r.status < 300:
                state["register_ok"] = True
                log.info("[register] completion %s → account created", r.status)
            if CONFIRM_ENDPOINT in r.url:
                state["status"] = r.status
                try:
                    state["retry_after"] = int(
                        (dict(r.headers).get("retry-after") or 0))
                except Exception:  # noqa: BLE001
                    state["retry_after"] = 0

        async def on_resp_body(r):
            if REGISTER_ENDPOINT in r.url and r.status >= 400:
                try:
                    b = await r.text()
                    log.warning("[register] %s body=%s", r.status, b[:400])
                    log.warning("[register] req=%s", (r.request.post_data or "")[:400])
                except Exception:  # noqa: BLE001
                    pass
            if CONFIRM_ENDPOINT in r.url and r.status >= 400:
                try:
                    txt = await r.text()
                    state["detail"] = txt[:300]
                except Exception:  # noqa: BLE001
                    pass

        def _log_api(r):
            try:
                if "/api/" in r.url and r.status >= 400:
                    log.warning("[net] %s %s", r.status, r.url[:130])
            except Exception:  # noqa: BLE001
                pass

        page.on("response", on_resp)
        page.on("response", on_resp_body)
        page.on("response", _log_api)

        try:
            await page.goto(cfg.target.url, wait_until="domcontentloaded",
                            timeout=75_000)
        except Exception as e:  # noqa: BLE001
            # slow / dead residential session -> worker next proxy pe retry karega
            log.warning("nav fail: %s", repr(e)[:120])
            res.note = f"nav_fail: {repr(e)[:90]}"
            res.state = "NAV_FAIL"
            return res
        await page.wait_for_timeout(random.randint(1800, 3200))

        # ---------------------------------------------------- email step
        box = None
        for sel in EMAIL_SELECTORS:
            box = await _vis(page, sel, 2500)
            if box:
                break
        if not box:
            res.note = "email field nahi mila"
            await _shot(page, shot_prefix, "no_email", res.screens)
            return res

        # slow proxy pe React late bind karta hai -> value verify karke retype
        for attempt in range(3):
            await box.click()
            try:
                await box.fill("")
            except Exception:  # noqa: BLE001
                pass
            await page.keyboard.type(email, delay=random.randint(70, 120))
            await page.wait_for_timeout(random.randint(600, 1000))
            try:
                val = await box.input_value()
            except Exception:  # noqa: BLE001
                val = ""
            if val.strip().lower() == email.lower():
                break
            log.warning("email field value mismatch (%r) — retry %s", val[:40], attempt + 1)
            await page.wait_for_timeout(1200)

        clicked = False
        for _ in range(12):
            for sel in ["button:has-text('Continue')", "button[type='submit']"]:
                b = await _vis(page, sel, 1200)
                if not b:
                    continue
                try:
                    if await b.is_enabled():
                        await b.click()
                        clicked = True
                        break
                except Exception:  # noqa: BLE001
                    continue
            if clicked:
                break
            await page.wait_for_timeout(800)
        if not clicked:
            res.note = "Continue button nahi mila"
            return res

        otp_box = None
        for _ in range(25):
            await page.wait_for_timeout(800)
            for sel in OTP_SELECTORS:
                otp_box = await _vis(page, sel, 700)
                if otp_box:
                    break
            if otp_box:
                break
        if not otp_box:
            res.note = f"OTP screen nahi aayi: {(await _text(page))[:150]}"
            await _shot(page, shot_prefix, "no_otp", res.screens)
            return res
        log.info("[%s] OTP screen", email)
        if dry_run:
            res.note = "dry-run: OTP screen tak pahunche, submit nahi kiya"
            await _shot(page, shot_prefix, "dryrun", res.screens)
            return res

        # ---------------------------------------------------- attempts
        for attempt in range(1, max_attempts + 1):
            res.attempts = attempt
            since = time.time() - 30 if attempt == 1 else time.time() - 5
            otp = await mailer.wait_for(email, since_ts=since)
            if not otp.code:
                res.note = "code mail nahi aayi"
                await _shot(page, shot_prefix, f"nomail{attempt}", res.screens)
                return res
            res.code = otp.code
            log.info("[%s] code=%s (try %s)", email, otp.code, attempt)

            state.update({"status": 0, "detail": "", "retry_after": 0})

            # LIVE: Meta 6th digit pe khud submit kar deta hai (koi Confirm click
            # nahi chahiye). Isliye type karke stage machine chalao.
            typed = await _type_code(page, otp_box, otp.code)
            log.info("[%s] code typed=%s", email, typed)

            stage = await _advance_to_login(page, cfg, shot_prefix, res.screens,
                                            max_wait=200, flags=state)
            if stage == "age_check":
                res.note = "age_check: is IP pe Meta ne card verification maangi"
                res.state = "AGE_CHECK"
                return res
            if stage == "human":
                res.note = "human_check: Meta ne human verification gate lagaya"
                res.state = "HUMAN_CHECK"
                return res
            log.info("[%s] stage=%s", email, stage)

            if stage in ("loggedin", "created"):
                if stage == "created":
                    # account ban gaya — onboarding/waitlist tak le jao,
                    # phir session save karo (user ka apna flow: waitlist → proxy switch)
                    try:
                        await _walk_onboarding(page, shot_prefix, res.screens)
                    except Exception:  # noqa: BLE001
                        pass
                res.ok = True
                safe = email.split("@")[0].replace("+", "_")
                acc_dir = cfg.path("accounts", ".keep").parent
                path = acc_dir / f"{safe}.json"
                await session.context.storage_state(path=str(path))
                res.state = str(path)
                log.info("[%s] ✅ account ban gaya → %s", email, path.name)
                return res

            txt = await _text(page)
            low = txt.lower()

            # ---------------- fail: 429? expired? ----------------
            if state["status"] == 429:
                res.rate_limited += 1
                wait = state["retry_after"] or cooldown
                log.warning("[%s] 429 rate limit — %ss cooldown (try %s/%s)",
                            email, wait, attempt, max_attempts)
                res.note = f"429 rate limit on confirm (try {attempt})"
                await page.wait_for_timeout(wait * 1000)
            elif stage == "otp":
                res.note = f"OTP screen pe atka (try {attempt})"
                await page.wait_for_timeout(random.randint(4_000, 7_000))
            else:
                res.note = f"{stage}: {txt[:120]}"
                await page.wait_for_timeout(random.randint(5_000, 9_000))

            # naya code maango
            clicked_resend = False
            for name in RESEND_TEXTS:
                b = await _vis(page, f"button:has-text('{name}')", 1500)
                if b:
                    await b.click()
                    clicked_resend = True
                    log.info("[%s] resend clicked", email)
                    break
            if not clicked_resend:
                res.note += " | resend button nahi mila"
                return res
            await page.wait_for_timeout(3000)

        return res
    finally:
        if session:
            try:
                await session.close()
            except Exception:  # noqa: BLE001
                pass
        if stop_chain:
            try:
                await stop_chain()
            except Exception:  # noqa: BLE001
                pass

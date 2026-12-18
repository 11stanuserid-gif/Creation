"""panel.py — web admin panel (FastAPI).

Pehli baar khologe to /setup page aayega: bot token + admin IDs + panel password.
Uske baad sab kuch yahin se: CDP browser, captcha, proxies, mail, run settings,
user-panel ON/OFF, accounts list, live logs, start/stop run.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import io
import json
import os
import secrets
import shutil
import socket
import ssl
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, runner, settings

ROOT = Path(__file__).resolve().parent.parent
COOKIE = "zp_auth"
SECRET = db.sget("panel_secret") or secrets.token_urlsafe(32)
if not db.sget("panel_secret"):
    db.sset("panel_secret", SECRET)

app = FastAPI(title="Muse Deploy Panel", docs_url=None, redoc_url=None)


# ------------------------------------------------------------------ auth utils
def _sign(value: str) -> str:
    return hmac.new(SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]


def make_token() -> str:
    ts = str(int(time.time()))
    return f"{ts}.{_sign(ts)}"


def check_token(tok: str) -> bool:
    try:
        ts, sig = tok.split(".", 1)
    except ValueError:
        return False
    if not hmac.compare_digest(sig, _sign(ts)):
        return False
    return time.time() - int(ts) < 7 * 86400


def logged_in(req: Request) -> bool:
    return check_token(req.cookies.get(COOKIE, ""))


# ----------------------------------------------------------------------- views
CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
background:#0b0f16;color:#e6edf7;line-height:1.5;padding:18px}
a{color:#7cc4ff;text-decoration:none}
.wrap{max-width:1020px;margin:0 auto}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;
margin-bottom:18px;flex-wrap:wrap}
h1{font-size:20px;font-weight:700;letter-spacing:-.3px}
h1 span{color:#5be49b}
.badge{font-size:11px;padding:3px 9px;border-radius:99px;background:#132033;
border:1px solid #1e3350;color:#8fb4dc}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:18px}
.card{background:#111826;border:1px solid #1b2739;border-radius:12px;padding:14px}
.card .k{font-size:11px;color:#7e93ad;text-transform:uppercase;letter-spacing:.6px}
.card .v{font-size:20px;font-weight:700;margin-top:4px}
.card .v.ok{color:#5be49b}.card .v.warn{color:#ffcc66}.card .v.bad{color:#ff7b72}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px}
nav a{padding:8px 14px;border-radius:9px;background:#111826;border:1px solid #1b2739;
font-size:13px;color:#a9bdd6}
nav a.on{background:#17304d;border-color:#2a4f7a;color:#d6ebff}
section{background:#111826;border:1px solid #1b2739;border-radius:14px;padding:18px;margin-bottom:16px}
section h2{font-size:15px;margin-bottom:12px;color:#cfe3ff}
label{display:block;font-size:12px;color:#8ba3bf;margin:12px 0 5px}
input,textarea,select{width:100%;background:#0c121d;border:1px solid #22304a;color:#e6edf7;
padding:10px 12px;border-radius:9px;font-size:13px;font-family:inherit}
input:focus,textarea:focus{outline:none;border-color:#3a6ea5}
textarea{min-height:110px;font-family:ui-monospace,Menlo,monospace;font-size:12px}
.hint{font-size:11px;color:#61798f;margin-top:4px}
button{cursor:pointer;border:0;border-radius:9px;padding:10px 18px;font-size:13px;font-weight:600;
background:#2f7fe0;color:#fff;margin-top:14px}
button.ghost{background:#1b2739;color:#bcd3ea;border:1px solid #26374f}
button.danger{background:#a8323a}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #1b2739}
th{color:#7e93ad;font-weight:600;font-size:11px;text-transform:uppercase}
pre{background:#0a0f18;border:1px solid #1b2739;border-radius:10px;padding:12px;
font-size:11.5px;overflow:auto;max-height:420px;color:#a9c4de;white-space:pre-wrap}
.flash{background:#14324a;border:1px solid #2a4f7a;padding:10px 14px;border-radius:10px;
font-size:13px;margin-bottom:14px}
.err{background:#3a1717;border-color:#7a2a2a}
.tag{font-size:10.5px;padding:2px 7px;border-radius:6px;background:#14263a;color:#87b7e6}
.center{max-width:420px;margin:8vh auto}
.foot{font-size:11px;color:#4d6275;text-align:center;margin-top:22px}
"""

HELP = "Sab settings DB me save hoti hain — restart/deploy ke baad bhi bachi rehti hain."


def page(title: str, body: str, flash: str = "", err: bool = False) -> str:
    flash_html = f'<div class="flash{" err" if err else ""}">{flash}</div>' if flash else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{CSS}</style></head><body>
<div class="wrap">{flash_html}{body}
<div class="foot">Muse Deploy Panel · {time.strftime('%Y-%m-%d %H:%M')} UTC</div>
</div></body></html>"""


def field_html(key: str, val: str) -> str:
    default, group, label, ftype, help_text = settings.FIELDS[key]
    hint = f'<div class="hint">{help_text}</div>' if help_text else ""
    esc = html.escape
    if ftype == "bool":
        opts = ('<option value="1" selected>ON</option><option value="0">OFF</option>'
                if val in ("1", "true") else
                '<option value="1">ON</option><option value="0" selected>OFF</option>')
        return f'<label>{label}</label><select name="{key}">{opts}</select>{hint}'
    if ftype == "textarea":
        return f'<label>{label}</label><textarea name="{key}">{esc(val)}</textarea>{hint}'
    if ftype == "secret":
        # value kabhi HTML me nahi jata — sirf masked preview + "clear" option
        ph = settings.mask(val) if val else "not set"
        clear = (f'<label style="font-size:11px;color:#7e93ad;margin-top:6px">'
                 f'<input type="checkbox" name="clear_{key}" value="1" '
                 f'style="width:auto;margin-right:6px">clear / hatao</label>') if val else ""
        return (f'<label>{label}</label>'
                f'<input type="password" name="{key}" value="" placeholder="{esc(ph)}" '
                f'autocomplete="new-password">{hint}{clear}')
    if ftype == "int":
        return f'<label>{label}</label><input type="number" name="{key}" value="{esc(val)}">{hint}'
    return f'<label>{label}</label><input name="{key}" value="{esc(val)}">{hint}'


def group_form(group: str) -> str:
    keys = [k for k, v in settings.FIELDS.items() if v[1] == group]
    inner = "".join(field_html(k, settings.get(k)) for k in keys)
    return f"""<form method="post" action="/save">
<input type="hidden" name="group" value="{group}">
{inner}
<button type="submit">Save {settings.GROUPS[group]}</button>
</form>"""


def setup_page(flash: str = "", err: bool = False) -> str:
    body = f"""
<div class="center" style="max-width:520px">
<h1 style="margin-bottom:6px">Zaka <span>Muse Deploy</span></h1>
<p style="color:#7e93ad;font-size:13px;margin-bottom:16px">
Pehli baar setup — bot token, admin ID aur panel password bharo. {HELP}</p>
<section>
<form method="post" action="/setup">
<label>Telegram bot token</label>
<input name="bot_token" placeholder="123456789:AA..." autocomplete="off">
<div class="hint">@BotFather → /newbot → token copy karo</div>
<label>Admin Telegram IDs</label>
<input name="admin_ids" placeholder="123456789,987654321">
<div class="hint">Apni numeric ID @userinfobot se milegi. Comma se multiple.</div>
<label>Admin panel password</label>
<input name="panel_password" placeholder="kuch strong" autocomplete="off">
<label>Public URL (optional)</label>
<input name="public_url" placeholder="https://your-app.onrender.com">
<div class="hint">Deploy ke baad jo URL mile — bot me panel link isi se banega</div>
<button type="submit">Setup complete karo</button>
</form>
</section>
</div>"""
    return page("Setup", body, flash, err)


def login_page(flash: str = "", err: bool = False) -> str:
    body = """
<div class="center">
<h1 style="margin-bottom:16px">Admin panel</h1>
<section>
<form method="post" action="/login">
<label>Password</label>
<input type="password" name="password" autocomplete="current-password" autofocus>
<button type="submit">Login</button>
</form>
</section></div>"""
    return page("Login", body, flash, err)


def dashboard(flash: str = "", err: bool = False) -> str:
    st = runner.status()
    stats = db.stats()
    bot_on = "ON" if settings.get_bool("user_panel_enabled") else "OFF"
    running = st["running"]
    cards = f"""
<div class="grid">
  <div class="card"><div class="k">Accounts</div><div class="v ok">{stats['total']}</div></div>
  <div class="card"><div class="k">Active</div><div class="v ok">{stats['active']}</div></div>
  <div class="card"><div class="k">Last run</div>
    <div class="v {'warn' if running else ''}">#{st['run_id'] or '-'}</div></div>
  <div class="card"><div class="k">Progress</div>
    <div class="v">{st['ok']} OK / {st['failed']} fail</div></div>
  <div class="card"><div class="k">User panel</div>
    <div class="v {'ok' if bot_on=='ON' else 'warn'}">{bot_on}</div></div>
  <div class="card"><div class="k">Proxies</div>
    <div class="v">{len([x for x in settings.get('proxy_list').splitlines() if x.strip()])}</div></div>
</div>"""

    actions = f"""
<section><h2>Controls</h2>
<div class="row">
<form method="post" action="/action/run" style="display:flex;gap:8px;align-items:end">
  <div><label>Accounts</label>
  <input type="number" name="n" value="{settings.get_int('run_total',10)}" style="width:110px"></div>
  <button type="submit" {"disabled" if running else ""}>Start run</button>
</form>
<form method="post" action="/action/stop">
  <button class="danger" type="submit" {"disabled" if not running else ""}>Stop</button></form>
<form method="post" action="/action/toggle_user_panel">
  <button class="ghost" type="submit">User panel: {bot_on} → {'OFF' if bot_on=='ON' else 'ON'}</button></form>
<a href="/download/accounts.zip"><button class="ghost" type="button">Sessions ZIP</button></a>
</div>
<div class="hint" style="margin-top:10px">Status: <b>{html.escape(str(st['status']))}</b> ·
run #{st['run_id'] or '-'} · {st['ok']}/{st['total']} done · log {html.escape(str(st['log'] or '-'))}</div>
</section>"""

    tests = """
<section><h2>Connection tests</h2>
<div class="row">
<form method="post" action="/action/test/proxy"><button class="ghost">Test proxy</button></form>
<form method="post" action="/action/test/captcha"><button class="ghost">Test captcha key</button></form>
<form method="post" action="/action/test/mail"><button class="ghost">Test IMAP</button></form>
<form method="post" action="/action/test/cdp"><button class="ghost">Test CDP browser</button></form>
<form method="post" action="/action/test/target"><button class="ghost">Test target URL</button></form>
</div></section>"""

    groups = ["bot", "browser", "captcha", "proxy", "mail", "target", "run"]
    forms = "".join(
        f"<section><h2>{settings.GROUPS[g]}</h2>{group_form(g)}</section>" for g in groups
    )

    accounts = db.list_accounts(50)
    rows = "".join(
        f"<tr><td>{a['id']}</td><td>{html.escape(a['email'] or '-')}</td>"
        f"<td>{html.escape(a['status'] or '')}</td>"
        f"<td>{'yes' if a['session_path'] else '-'}</td>"
        f"<td>{time.strftime('%m-%d %H:%M', time.localtime(a['created_at']))}</td></tr>"
        for a in accounts
    ) or "<tr><td colspan='5' style='color:#61798f'>Abhi koi account nahi</td></tr>"
    acc_html = f"""<section><h2>Accounts (last 50)</h2>
<table><tr><th>#</th><th>Email</th><th>Status</th><th>Session</th><th>Created</th></tr>
{rows}</table></section>"""

    logs = runner.tail(80).replace("<", "&lt;")
    log_html = f"<section><h2>Live log</h2><pre>{logs}</pre></section>"

    brand = html.escape(settings.get("brand_name") or "")
    body = f"""<header><h1>Zaka <span>Muse Deploy</span></h1>
<div class="row"><span class="badge">{brand}</span>
<a href="/logout"><button class="ghost" type="button">Logout</button></a></div></header>
{cards}{actions}{tests}{forms}{acc_html}{log_html}"""
    return page("Panel", body, flash, err)


# --------------------------------------------------------------------- helpers
def _tcp_check(host: str, port: int, tls: bool = False, timeout: float = 8.0) -> str:
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        if tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            s = ctx.wrap_socket(s, server_hostname=host)
        s.close()
        return f"OK — {host}:{port} reachable"
    except Exception as e:  # noqa: BLE001
        return f"FAIL — {host}:{port}: {e}"


async def _proxy_test() -> str:
    from muse.proxies import ProxyPool

    cfg = settings.build_muse_cfg()
    pool = ProxyPool(cfg)
    if not pool.static and not pool.api_url:
        return "Proxy list khaali hai — direct connection (flag risk)."
    lines = []
    tried = 0
    for raw in pool.static[:5]:
        p = await pool.acquire(f"t{tried}")
        tried += 1
        if not p:
            continue
        ok = await pool.health_check(p)
        lines.append(f"{'OK ' if ok else 'DEAD'} {p.url.split('@')[-1]} {p.ip or ''}")
        if not ok and tried >= 3:
            break
    if not lines and pool.api_url:
        p = await pool.acquire("api-test")
        if p:
            ok = await pool.health_check(p)
            lines.append(f"{'OK ' if ok else 'DEAD'} {p.url.split('@')[-1]}")
    return " | ".join(lines) or "Koi proxy test nahi hua."


def _captcha_test() -> str:
    base = settings.get("captcha_base_url").rstrip("/")
    key = settings.get("captcha_api_key")
    if not base or not key:
        return "Base URL ya API key khaali hai."
    import httpx

    try:
        with httpx.Client(timeout=20) as c:
            r = c.get(base + "/", headers={"X-API-Key": key})
        return f"API reachable — HTTP {r.status_code} (key {'set' if key else 'missing'})"
    except Exception as e:  # noqa: BLE001
        return f"FAIL — {e}"


def _mail_test() -> str:
    import imaplib

    host = settings.get("imap_host")
    user = settings.get("imap_user")
    pw = settings.get("imap_pass")
    if not (host and user and pw):
        return "IMAP host/user/password khaali hai (guerrilla use kar rahe ho to zaroorat nahi)."
    try:
        m = imaplib.IMAP4_SSL(host, settings.get_int("imap_port", 993))
        m.login(user, pw)
        typ, data = m.select("INBOX")
        cnt = data[0].decode() if data and data[0] else "?"
        m.logout()
        return f"OK — login success, INBOX {cnt} messages"
    except Exception as e:  # noqa: BLE001
        return f"FAIL — {e}"


def _cdp_test() -> str:
    url = settings.get("cdp_url")
    if not url:
        return "CDP URL khaali — local Chromium use hoga (server pe xvfb chahiye)."
    u = urlparse(url)
    host, port = u.hostname, u.port or (443 if u.scheme in ("wss", "https") else 80)
    if not host:
        return "CDP URL parse nahi hua."
    return _tcp_check(host, port, tls=u.scheme in ("wss", "https"))


def _target_test() -> str:
    import httpx

    url = settings.get("target_url") or "https://muse.ai/"
    try:
        with httpx.Client(timeout=25, follow_redirects=True) as c:
            r = c.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        return f"OK — HTTP {r.status_code}, {len(r.text)} bytes"
    except Exception as e:  # noqa: BLE001
        return f"FAIL — {e}"


async def _safe(awaitable) -> str:
    """Test helper — kabhi 500 na de, hamesha readable string de."""
    try:
        return await awaitable
    except Exception as e:  # noqa: BLE001
        return f"FAIL — {type(e).__name__}: {e}"


# ---------------------------------------------------------------------- routes
@app.get("/", response_class=HTMLResponse)
async def root(req: Request):
    if db.need_setup():
        return RedirectResponse("/setup")
    if not logged_in(req):
        return RedirectResponse("/login")
    return HTMLResponse(dashboard())


@app.get("/setup", response_class=HTMLResponse)
async def setup_get():
    if not db.need_setup():
        return RedirectResponse("/login")
    return HTMLResponse(setup_page())


@app.post("/setup", response_class=HTMLResponse)
async def setup_post(bot_token: str = Form(""), admin_ids: str = Form(""),
                     panel_password: str = Form(""), public_url: str = Form("")):
    if not bot_token.strip():
        return HTMLResponse(setup_page("Bot token zaroori hai.", True))
    ids = [x.strip() for x in admin_ids.replace(";", ",").split(",") if x.strip()]
    if not ids or not all(i.lstrip("-").isdigit() for i in ids):
        return HTMLResponse(setup_page("Admin ID numeric honi chahiye (e.g. 123456789).", True))
    settings.set_many({"bot_token": bot_token, "admin_ids": ",".join(ids),
                       "public_url": public_url,
                       "panel_password": panel_password or db.sget("panel_password")})
    db.event("info", "setup", "first-run setup complete")
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE, make_token(), httponly=True, samesite="lax",
                    max_age=7 * 86400)
    return resp


@app.get("/login", response_class=HTMLResponse)
async def login_get():
    if db.need_setup():
        return RedirectResponse("/setup")
    return HTMLResponse(login_page())


@app.post("/login", response_class=HTMLResponse)
async def login_post(password: str = Form("")):
    if not hmac.compare_digest(password, settings.get("panel_password")):
        return HTMLResponse(login_page("Password galat hai.", True))
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE, make_token(), httponly=True, samesite="lax", max_age=7 * 86400)
    return resp


@app.get("/logout")
async def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@app.post("/save")
async def save(req: Request, group: str = Form("")):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    form = await req.form()
    values: dict[str, str] = {}
    for k, v in form.items():
        if k not in settings.FIELDS:
            continue
        ftype = settings.FIELDS[k][3]
        if ftype == "secret":
            # khaali = purana rehne do; "clear" tick = hatao
            if str(v).strip():
                values[k] = str(v).strip()
            elif form.get(f"clear_{k}"):
                values[k] = ""
        else:
            values[k] = str(v).strip()
    settings.set_many(values)
    db.event("info", "panel", f"settings saved: {group or 'mixed'}")
    return RedirectResponse("/", status_code=303)


@app.post("/action/run")
async def act_run(req: Request, n: int = Form(...)):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    ok, msg = runner.start(max(1, min(200, n)))
    db.event("info" if ok else "warn", "panel", msg)
    return RedirectResponse("/", status_code=303)


@app.post("/action/stop")
async def act_stop(req: Request):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    msg = runner.stop(force=True)
    db.event("warn", "panel", msg)
    return RedirectResponse("/", status_code=303)


@app.post("/action/toggle_user_panel")
async def act_toggle(req: Request):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    new = "0" if settings.get_bool("user_panel_enabled") else "1"
    db.sset("user_panel_enabled", new)
    db.event("info", "panel", f"user panel → {'ON' if new == '1' else 'OFF'}")
    return RedirectResponse("/", status_code=303)


@app.post("/action/test/{kind}", response_class=HTMLResponse)
async def act_test(req: Request, kind: str):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    if kind == "proxy":
        res = await _safe(_proxy_test())
    elif kind == "captcha":
        res = await _safe(asyncio.to_thread(_captcha_test))
    elif kind == "mail":
        res = await _safe(asyncio.to_thread(_mail_test))
    elif kind == "cdp":
        res = await _safe(asyncio.to_thread(_cdp_test))
    elif kind == "target":
        res = await _safe(asyncio.to_thread(_target_test))
    else:
        res = "Unknown test"
    db.event("info", "panel", f"test {kind}: {res}"[:400])
    return HTMLResponse(dashboard(f"<b>{kind}</b>: {res}"))


@app.get("/download/accounts.zip")
async def download_accounts(req: Request):
    if not logged_in(req):
        return RedirectResponse("/login", status_code=303)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("accounts.json", json.dumps(db.list_accounts(10000), indent=2))
        acc_dir = ROOT / "accounts"
        if acc_dir.exists():
            for p in acc_dir.glob("*.json"):
                try:
                    z.write(p, f"sessions/{p.name}")
                except Exception:  # noqa: BLE001
                    pass
    buf.seek(0)
    return Response(
        buf.read(), media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="muse-accounts.zip"'},
    )


@app.get("/api/status")
async def api_status(req: Request):
    if not logged_in(req):
        # bot ke liye token-based access bhi de do
        tok = req.headers.get("x-panel-token", "")
        if not hmac.compare_digest(tok, SECRET[:16]):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
    return JSONResponse({
        "run": runner.status(),
        "stats": db.stats(),
        "user_panel": settings.get_bool("user_panel_enabled"),
        "bot": bool(settings.get("bot_token")),
        "events": db.recent_events(15),
    })


@app.get("/healthz")
async def healthz():
    return {"ok": True, "t": time.time()}

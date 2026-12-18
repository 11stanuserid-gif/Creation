# Muse Deploy — bot + admin panel + bulk signup engine

Ek repo, ek container, ek URL. Deploy karo → panel kholo → sab kuch panel se control karo.

```
┌──────────────────────────────────────────────────────────────┐
│  Telegram bot  ──►  admin panel + user panel (ON/OFF)         │
│  Web panel     ──►  Chromium/CDP · captcha · proxies · IMAP   │
│  Signup engine ──►  alag process (crash-safe, live logs)      │
└──────────────────────────────────────────────────────────────┘
```

[![CI](https://github.com/USER/REPO/actions/workflows/ci.yml/badge.svg)](../../actions)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![docker](https://img.shields.io/badge/docker-ready-2496ED)

---

## Quick start (3 commands)

```bash
git clone <TUMHARA_REPO_URL> muse-deploy && cd muse-deploy
sudo bash deploy.sh
# panel: http://SERVER_IP:8000   → /setup pe bot token + admin ID daalo
```

Local machine pe:

```bash
docker build -t muse-deploy .
docker run -d --name muse-deploy --restart unless-stopped \
  -p 8000:8000 -v ${PWD}/data:/data -e APP_DATA_DIR=/data muse-deploy
```

Baaki har platform (Render / Railway / Fly.io / VPS bina Docker / Windows / macOS):
👉 **[DEPLOY.md](DEPLOY.md)**

Code GitHub pe daalna hai? 👉 **[docs/GITHUB.md](docs/GITHUB.md)** · `bash push-to-github.sh <REPO_URL>`

---

## Features

**Admin panel (web)**
- Telegram token, admin IDs, brand name, panel password, **user panel ON/OFF**
- Chromium **CDP/WS URL** (Browserless / BrightData / ZenRows) ya local chromium
- Captcha solver — provider + **base URL + API key** (`coinivo / 2captcha / capsolver / anticaptcha / yescaptcha`)
- Proxies — plain list ya **rotating API URL** (`{session}` / `{country}` placeholders)
- Email/OTP — `guerrilla / tempmail / imap` + catch-all domain
- Run controls — accounts count, parallel, stagger, confirm attempts, 429 cooldown, OTP wait
- Live logs, accounts list, **sessions ZIP**, 5 connection tests (proxy · captcha · IMAP · CDP · target)
- Secrets masked (`ark_••••••••_Xmy`) — HTML me plain text me nahi jate; khaali = purana rehta, `clear` = delete

**Telegram bot**

| Role | Commands / buttons |
|---|---|
| Admin | `/start` `/admin` `/status` `/id` · Status · Accounts · Run · Stop · Test all · User panel ON/OFF · Panel link |
| User (jab ON ho) | `/start` → request bhejna → admin ke paas aati hai |

**Engine**
- Playwright/CDP browser, stealth fingerprint, human typing/mouse
- OTP auto-read (IMAP / disposable), 429-aware confirm retry, proxy rotation
- Crash-safe: engine alag process me — bot/panel zinda rehte hain
- Per-account JSON events → panel live log + SQLite state

---

## Pehli baar (first run)

Deploy hote hi console me:

```
Panel      : https://your-app.onrender.com
Password   : Xy9kQ2mBp
Bot token  : ❌ missing
👉 SETUP: https://your-app.onrender.com/setup
```

1. `/setup` kholo (TTY pe terminal khud poochhega)
2. **Bot token** (@BotFather → `/newbot`) · **Admin IDs** (@userinfobot) · **password**
3. Save → panel khul jayega, bot khud start
4. Panel me proxies / captcha / mail bharo → 5 tests green → **Start run**

---

## Panel sections

| Section | Kya set hota hai |
|---|---|
| Telegram Bot | token, admin IDs, brand, password, public URL, **user panel ON/OFF** |
| Chromium / Browser | CDP URL, headless, chromium path, stealth |
| Captcha Solver | provider, base URL, API key, ON/OFF |
| Proxies | list (1 line = 1 proxy) ya rotating API URL + country |
| Email / OTP | provider, IMAP host/port/user/pass, catch-all domain |
| Target | target URL |
| Run Settings | accounts per run, parallel, stagger, confirm attempts, 429 cooldown, OTP wait |

---

## Files

```
app/
  main.py      ek process: uvicorn (panel) + bot polling + wizard
  panel.py     FastAPI admin panel (login, setup, save, run/stop, tests, zip)
  bot.py       aiogram bot (admin panel + user panel)
  engine.py    signup engine (alag process, JSON events stdout)
  runner.py    engine subprocess manager (start/stop/log tail/STOP flag)
  settings.py  DB settings <-> muse config bridge (+ env seed + public URL detect)
  db.py        SQLite: settings, accounts, runs, events
  wizard.py    terminal first-run wizard
muse/          pipeline: browser/CDP, captcha, proxies, chain_proxy, mailer, flow, human
scripts/       CLI helpers (create_one, check_proxies, check_accounts, phone_v2)
config.yaml    pipeline defaults (panel override karta hai)
Dockerfile · docker-compose.yml · render.yaml · railway.json · fly.toml · Procfile
deploy.sh      VPS one-command deploy
push-to-github.sh  ek command me GitHub push
DEPLOY.md      har platform ka step-by-step
docs/GITHUB.md GitHub push guide
```

---

## Env vars (optional)

Sab kuch panel se bhi hota hai. Env sirf **first boot** pe seed hota hai, uske baad DB truth hai.

```env
PORT=8000
NO_WIZARD=1                 # 1 = terminal wizard skip (cloud)
APP_DATA_DIR=/data          # DB + sessions permanent
PANEL_PASSWORD=...
TG_BOT_TOKEN=...
TG_ADMIN_IDS=123456789
PUBLIC_URL=https://...
BROWSER_CDP_URL=wss://...
HEADLESS=1
CAPTCHA_BASE_URL=...  CAPTCHA_API_KEY=...
PROXY_LIST=...  PROXY_API_URL=...  PROXY_COUNTRY=us
MAIL_PROVIDER=guerrilla  IMAP_HOST=...  IMAP_USER=...  IMAP_PASS=...  MAIL_DOMAIN=...
```

`.env.example` copy karke `.env` banao. `.env` **kabhi commit nahi hota**.

---

## Health + data

| Endpoint | Kaam |
|---|---|
| `GET /healthz` | `{"ok":true}` — Render/Railway/Fly health check |
| `GET /api/status` | JSON status (cookie ya `x-panel-token`) |

- DB: `/data/app.db`
- Logs: `/app/logs/run_*.log`
- Screens: `/app/screens/`
- Sessions: `/app/accounts/`

> ⚠️ **`/data` volume zaroori hai** — warna redeploy pe settings + sessions ud jayenge.

---

## Commands

```bash
make help          # saari commands
make install       # local venv + deps + chromium
make run           # local run (HEADLESS=0)
make docker-up     # compose se start
make docker-logs   # logs
make zip           # clean zip (data/secrets ke bina)
make push URL=https://github.com/USER/REPO.git
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Panel nahi khul raha | `docker logs muse-deploy` · port 8000 / firewall |
| Bot reply nahi kar raha | panel me token + admin ID save? |
| Redeploy pe settings gayab | `/data` volume mount nahi hai |
| Chromium crash / OOM | RAM 2 GB se kam |
| Proxy test fail | list purani (TTL) → fresh list ya rotating API |
| Run start hote hi fail | live log — proxy / CDP / captcha missing |

Poora matrix: [DEPLOY.md § Troubleshooting](DEPLOY.md#14-troubleshooting)

---

## License

[MIT](LICENSE)

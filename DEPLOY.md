# DEPLOY.md — poora deploy guide (har tarika, step by step)

Is repo me ek hi container chalta hai jisme 3 cheezein hain:

| Cheez | Kya karti hai |
|---|---|
| **Telegram bot** | admin panel + user panel (ON/OFF admin ke haath me) |
| **Web admin panel** | Chromium/CDP, captcha key, proxies, mail/IMAP, run settings, live logs, sessions ZIP |
| **Signup engine** | bulk runner — alag process me, crash ho to bot/panel zinda rehte hain |

Deploy ke baad bas **ek URL** khulta hai — usme `/setup` pe pehli baar bot token + admin ID daal do, baaki sab panel se.

---

## 0. Kya chahiye (prerequisites)

### Server (VPS) minimum

| Cheez | Minimum | Recommended |
|---|---|---|
| RAM | **2 GB** | 4 GB |
| CPU | 2 vCPU | 2 vCPU |
| Disk | 20 GB | 25 GB |
| OS | Ubuntu 22.04 / 24.04 | Ubuntu 24.04 |
| Port | 8000 open (ya jo tum do) | — |

> ⚠️ 1 GB RAM pe Chromium crash hoga. Headful browser (Xvfb ke saath) chalta hai, uske liye 2 GB se kam mat lena.

### Accounts / keys (panel me bharne wali cheezein)

| Cheez | Kahan se | Zaroori? |
|---|---|---|
| Bot token | Telegram → @BotFather → `/newbot` | ✅ haan |
| Admin numeric ID | Telegram → @userinfobot | ✅ haan |
| Panel password | khud banao (ya auto-generate) | ✅ |
| Proxies (residential US) | apna provider (list ya rotating API) | strongly recommended |
| Captcha solver base URL + key | apna provider | optional (target pe captcha ho to) |
| Chromium CDP/WS URL | Browserless / BrightData / ZenRows | optional (khaali = local chromium) |
| IMAP / catch-all domain | Gmail app password + apna domain | optional (guerrilla default) |

---

## 1. VPS — ek command (sabse aasan)

Ubuntu 22.04/24.04 pe:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone <TUMHARA_REPO_URL> muse-deploy
cd muse-deploy
sudo bash deploy.sh
```

`deploy.sh` kya karta hai:
1. Docker nahi hai to install karta hai
2. daemon start karta hai
3. image build karta hai
4. container start karta hai (port 8000, data `/data` pe permanent)
5. live logs dikhata hai

Khatam hone pe terminal me ye aayega:

```
Panel      : http://localhost:8000
Password   : Xy9kQ2mBp
Bot token  : ❌ missing (panel me daalo)
Admin IDs  : —
👉 SETUP: http://localhost:8000/setup kholo
```

Panel kholo: `http://SERVER_IP:8000` (firewall me 8000 allow karna).

**TTY wala setup:** `docker run -it` / `ssh` se chalaya to terminal khud 3 sawaal poochhega (token, admin IDs, password). Cloud pe TTY nahi hota → wahan `/setup` web page.

---

## 2. VPS — manual Docker (agar script nahi chalana)

```bash
# 1) docker install (agar nahi hai)
curl -fsSL https://get.docker.com | sh

# 2) repo clone
git clone <TUMHARA_REPO_URL> muse-deploy && cd muse-deploy

# 3) data folder banao (permanent yahan rahega)
mkdir -p data logs screens accounts

# 4) build + run
docker compose up -d --build

# 5) logs dekho
docker compose logs -f --tail=80
```

**Ya compose ke bina, seedha:**

```bash
docker build -t muse-deploy .
docker run -d --name muse-deploy --restart unless-stopped \
  -p 8000:8000 \
  -v $(pwd)/data:/data \
  -v $(pwd)/logs:/app/logs \
  -v $(pwd)/screens:/app/screens \
  -v $(pwd)/accounts:/app/accounts \
  -e PORT=8000 -e NO_WIZARD=1 -e APP_DATA_DIR=/data \
  muse-deploy

docker logs -f muse-deploy
```

> ⚠️ **`/data` volume zaroori hai** — SQLite DB (`app.db`) + sessions wahan rehte hain. Volume ke bina redeploy/rebuild pe settings ud jayengi.

---

## 3. VPS — Docker ke bina (Python + systemd)

Docker nahi chahiye, direct Python:

```bash
# system deps (chromium ke liye)
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip git \
  libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 \
  libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 \
  libcairo2 libasound2t64 xvfb unzip curl

# code
git clone <TUMHARA_REPO_URL> muse-deploy && cd muse-deploy

# venv + deps
python3 -m venv .venv
. .venv/bin/activate
pip install -U pip
pip install -r requirements.txt
python -m playwright install chromium
python -m playwright install-deps chromium    # ek baar, sudo ke saath

# data dir
mkdir -p data logs screens accounts
```

Test run:

```bash
export APP_DATA_DIR="$PWD/data" PORT=8000 NO_WIZARD=1
python -m app.main
```

**systemd service (24x7 chalane ke liye):**

`/etc/systemd/system/muse-deploy.service`:

```ini
[Unit]
Description=Muse Deploy (bot + panel + engine)
After=network.target

[Service]
Type=simple
User=muse
WorkingDirectory=/opt/muse-deploy
Environment=APP_DATA_DIR=/opt/muse-deploy/data
Environment=PORT=8000
Environment=NO_WIZARD=1
Environment=HEADLESS=1
ExecStart=/opt/muse-deploy/.venv/bin/python -m app.main
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now muse-deploy
sudo systemctl status muse-deploy
sudo journalctl -u muse-deploy -f
```

> Note: `HEADLESS=1` server pe. Local desktop pe `HEADLESS=0` (browser window dikhti hai).

---

## 4. Domain + HTTPS (Caddy — 2 line)

DNS ka `A` record server IP pe point karo, phir:

```bash
sudo apt-get install -y caddy
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
panel.tumhara-domain.com {
    reverse_proxy 127.0.0.1:8000
}
EOF
sudo systemctl reload caddy
```

Bas — HTTPS auto (Let's Encrypt). Panel ab `https://panel.tumhara-domain.com`.

**nginx version (agar nginx pasand hai):**

```nginx
server {
    listen 80;
    server_name panel.tumhara-domain.com;
    client_max_body_size 50m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }
}
```

```bash
sudo certbot --nginx -d panel.tumhara-domain.com
```

HTTPS lene ke baad panel ke **Public URL** field me `https://panel.tumhara-domain.com` daal do — bot ke buttons me wahi link jayega.

---

## 5. Render (1-click blueprint)

1. Repo GitHub pe push karo (dekho `docs/GITHUB.md`)
2. Render → **New → Blueprint** → repo select → **Apply**
3. `render.yaml` khud padh lega: Docker build + `/data` disk (2 GB) + `/healthz` health check
4. Deploy ke baad service URL milega: `https://muse-deploy-xxxx.onrender.com`
5. Wo URL kholo → `/setup` → token + admin ID + password → Save

**Eligibility:** `plan: starter` (2 GB RAM) — free plan pe Chromium nahi chalega. Disk `/data` pe mount hoti hai to redeploy pe data safe.

Disk attach na ho (blueprint skip ho gaya) → Settings → Disks → Add Disk → mount path `/data`.

---

## 6. Railway

1. Repo push karo
2. Railway → **New Project → Deploy from GitHub repo**
3. `railway.json` + `Dockerfile` auto detect
4. **Volume add karo** → mount path **`/data`** (warna settings/sessions ud jayenge)
5. Variables (optional): `APP_DATA_DIR=/data`, `NO_WIZARD=1`, `PORT` Railway khud deta hai
6. Deploy → domain generate karo → `/setup` kholo

> Railway ka low tier 512 MB–1 GB deta hai → Chromium crash. 2 GB+ wala plan lena.

---

## 7. Fly.io

`fly.toml` repo me hai. Pehli baar:

```bash
fly auth login
fly launch --no-deploy --copy-config    # fly.toml use karega, app name badal lo
fly volumes create muse_data --size 3   # /data ke liye
fly deploy
fly open
```

Baad me update:

```bash
fly deploy
fly logs
```

RAM kam lage to `fly.toml` me `memory = "2gb"` kar do.

---

## 8. Docker kahin bhi (NAS / koyeb / bare metal / Windows Docker)

```bash
docker build -t muse-deploy .
docker run -d --name muse-deploy --restart unless-stopped \
  -p 8000:8000 -v $(pwd)/data:/data -e APP_DATA_DIR=/data -e NO_WIZARD=1 \
  muse-deploy
```

Kisi bhi Docker host pe same 2 command. `docker-compose.yml` bhi ready hai.

---

## 9. Apne computer pe (Windows / macOS / Linux)

### Windows — Docker Desktop

1. Docker Desktop install → restart
2. Zip extract / repo clone, us folder me PowerShell
3. `docker build -t muse-deploy .`
4. `docker run -d --name muse-deploy --restart unless-stopped -p 8000:8000 -v ${PWD}/data:/data -e APP_DATA_DIR=/data muse-deploy`
5. `http://localhost:8000/setup`

(cmd use kar rahe ho to `-v %cd%/data:/data`)

### Windows — direct Python

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
$env:APP_DATA_DIR="$PWD\data"
$env:HEADLESS="0"
python -m app.main
```

`HEADLESS=0` rakho — browser window dikhegi, touch/close mat karna. PC sleep off.

### macOS / Linux

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
APP_DATA_DIR="$PWD/data" HEADLESS=0 python -m app.main
```

> Ghar ka net residential IP hota hai — bahut jagah bina proxy page khulta hai. Bulk me ISP flag ka risk hai, isliye proxies chalu rakho.

---

## 10. Pehli baar setup (first run)

Deploy hote hi console me:

```
Panel      : https://your-app.onrender.com
Password   : Xy9kQ2mBp
Bot token  : ❌ missing
👉 SETUP: https://your-app.onrender.com/setup
```

1. `/setup` kholo (ya TTY pe terminal khud poochhega)
2. Bharo:
   - **Bot token** — @BotFather → `/newbot`
   - **Admin IDs** — @userinfobot se numeric ID, comma se multiple (`123456789,987654321`)
   - **Panel password** — console wala rakho ya naya
3. **Save** → panel khul jayega, bot khud start ho jayega
4. Panel me baaki sections bharo (neeche table)

Bot ko Telegram pe `/start` bhejo — admin panel aa jayega.

---

## 11. Panel sections — kya kahan bharna hai

| Section | Fields | Notes |
|---|---|---|
| **Telegram Bot** | token, admin IDs, brand name, panel password, public URL, **user panel ON/OFF** | user panel OFF = sirf admin |
| **Chromium / Browser** | CDP/WS URL, headless, chromium path, stealth | khaali CDP = deploy machine ka local chromium |
| **Captcha Solver** | provider, base URL, API key, ON/OFF | `coinivo \| 2captcha \| capsolver \| anticaptcha \| yescaptcha` |
| **Proxies** | proxy list (1 line = 1 proxy) ya rotating API URL + country | API me `{session}` / `{country}` placeholder |
| **Email / OTP** | provider (guerrilla / tempmail / imap), IMAP host+port+user+pass, catch-all domain | apna domain = sabse reliable |
| **Target** | target URL | default `https://muse.ai/` |
| **Run Settings** | accounts per run, parallel, stagger, confirm attempts, 429 cooldown, OTP wait | parallel `1` rakho |

Upar ke buttons: **Start run · Stop · User panel ON/OFF · Sessions ZIP** + 5 connection tests (**proxy · captcha · IMAP · CDP · target**) — sab green hone chahiye run se pehle.

**Secrets:** token/keys/passwords HTML me plain text me nahi jate — sirf masked preview (`ark_••••••••_Xmy`). Field khaali chhodo = purana rehta hai; `clear` tick = delete.

### Rotating proxy API format

```
https://provider.com/api?key=XXX&session={session}&country={country}&ttl=600
```

- `{session}` = har account ke liye naya value (acc1, acc2…)
- response: plain `http://user:pass@host:port` ya `{"proxy":"http://..."}` — dono chalega

### Catch-all domain (Cloudflare — 2 min)

1. Cloudflare → apna domain → **Email → Email Routing**
2. **Catch-all** → ON → forward to tumhara Gmail
3. Gmail pe **App Password** banao (2FA on hone ke baad)
4. Panel me: provider `imap`, host `imap.gmail.com`, port `993`, user, app password, `mail_domain` = tumhara domain

---

## 12. Env variables (optional — sab panel se bhi hota hai)

Env sirf **first boot** pe seed hota hai; uske baad DB truth hai.

```env
PORT=8000
NO_WIZARD=1                 # 1 = terminal wizard skip (cloud)
APP_DATA_DIR=/data          # DB + sessions ka permanent ghar
PANEL_PASSWORD=...          # na do to auto-generate
TG_BOT_TOKEN=...
TG_ADMIN_IDS=123456789
PUBLIC_URL=https://...      # Render/Railway pe auto detect
BROWSER_CDP_URL=wss://...
HEADLESS=1
CAPTCHA_BASE_URL=...  CAPTCHA_API_KEY=...
PROXY_LIST=...  PROXY_API_URL=...  PROXY_COUNTRY=us
MAIL_PROVIDER=guerrilla  IMAP_HOST=...  IMAP_USER=...  IMAP_PASS=...  MAIL_DOMAIN=...
```

---

## 13. Backup / update / restore

**Backup (DB + sessions):**

```bash
docker cp muse-deploy:/data/app.db ./backup-app.db
docker cp muse-deploy:/app/accounts ./backup-accounts
# ya panel se: "Sessions ZIP" button
```

**Update (naya code):**

```bash
cd muse-deploy
git pull
docker compose up -d --build      # data /data me safe rehta hai
docker compose logs -f --tail=80
```

**Restore:**

```bash
docker cp ./backup-app.db muse-deploy:/data/app.db
docker restart muse-deploy
```

---

## 14. Troubleshooting

| Problem | Fix |
|---|---|
| Panel nahi khul raha | port open? `docker logs muse-deploy` · firewall/security group me 8000 allow |
| Bot reply nahi kar raha | panel me token + admin ID save kiya? galat token pe console me error |
| Redeploy pe settings gayab | `/data` volume mount nahi hai (ya mount path galat) |
| Chromium crash / OOM | RAM 2 GB se kam · `--no-sandbox` image me already set hai |
| Run start hote hi fail | Live log dekho — proxy / CDP / captcha missing |
| Proxy test fail | list purani (TTL 90 min) → fresh list, ya rotating API URL |
| `/setup` loop me | `PANEL_PASSWORD` env aur DB mismatch — password reset ke liye `data/app.db` me `panel_password` row, ya container me `NO_WIZARD=1` ke saath `/login` try karo |
| Health check fail | `curl http://localhost:8000/healthz` → `{"ok":true}` aana chahiye |
| HTTPS ke baad bot button dead | panel ke **Public URL** me sahi `https://` URL daalo |

---

## 15. Security checklist (deploy se pehle)

- [ ] Strong `PANEL_PASSWORD` (auto-generated wala bhi theek hai)
- [ ] Server firewall: sirf 22 / 80 / 443 / 8000 (ya 8000 band karke sirf reverse proxy)
- [ ] `.env` kabhi git me commit mat karo (`.gitignore` me already hai)
- [ ] Repo **private** rakho agar config/tokens kabhi share kiye
- [ ] Panel ko public internet pe khula na chhodo bina password ke
- [ ] Token leak ho gaya → @BotFather se `/revoke`
- [ ] Proxy / captcha keys rotate karte raho

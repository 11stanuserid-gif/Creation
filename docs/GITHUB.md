# docs/GITHUB.md — code GitHub pe kaise daalein

Repo already ready hai (`.gitignore`, `.gitattributes`, `LICENSE`, CI workflow sab included). Push ke liye bas 3 cheezein chahiye.

---

## 1. Kya details chahiye (checklist)

| Cheez | Example | Kahan se |
|---|---|---|
| **Repo URL** | `https://github.com/USERNAME/muse-deploy.git` | repo banate waqt milta hai |
| **Repo naam** | `muse-deploy` | tum decide karo |
| **Visibility** | `private` (recommended) / `public` | — |
| **Git author name** | `Your Name` | `git config user.name` |
| **Git author email** | `you@example.com` | GitHub → Settings → Emails |
| **Auth** (ek chuno) | PAT token **ya** SSH key **ya** `gh` CLI login | neeche dekho |

> Sirf **repo URL + author email** kaafi hai agar tum apne computer pe ek baar `gh auth login` ya PAT set kar lo.

---

## 2. Sabse aasan: `gh` CLI (repo bhi khud banta hai)

```bash
# 1) gh install (Ubuntu/Debian)
sudo apt-get install -y gh          # macOS: brew install gh

# 2) login (browser me code daalna hai)
gh auth login

# 3) repo folder me jao aur ek command
cd muse-deploy
bash push-to-github.sh --create muse-deploy --private
```

Bas. `push-to-github.sh` khud: `git init` → commit → repo create → push `main`.

Public repo chahiye to `--private` ki jagah `--public`.

---

## 3. Manual tarika (bina `gh`)

### Step 1 — GitHub pe khali repo banao

GitHub → **New repository** → naam do → **Private** → **README/gitignore/LICENSE add mat karo** (humare paas already hai) → **Create**.

### Step 2 — PAT (Personal Access Token) banao

GitHub → Settings → Developer settings → **Personal access tokens → Fine-grained tokens** → Generate:

- **Repository access:** sirf ye repo (ya All)
- **Permissions:** `Contents: Read and write` (+ `Metadata: Read`)
- Expiry: 30–90 din

Token milega: `github_pat_xxxxxxxx...` — **kisi ko mat dena, sirf password ki jagah use karna**.

### Step 3 — push script chalao

```bash
cd muse-deploy
bash push-to-github.sh https://github.com/USERNAME/muse-deploy.git
```

Username poochhega → `USERNAME`, password poochhega → **PAT paste karo** (GitHub account password nahi chalega).

### Ya seedha commands (script ke bina)

```bash
cd muse-deploy
git init
git add .
git commit -m "Initial commit: bot + admin panel + signup engine"
git branch -M main
git remote add origin https://github.com/USERNAME/muse-deploy.git
git push -u origin main
```

---

## 4. SSH tarika (PAT nahi chahiye, ek baar setup)

```bash
ssh-keygen -t ed25519 -C "you@example.com"     # Enter, Enter, Enter
cat ~/.ssh/id_ed25519.pub                       # ye copy karo
```

GitHub → Settings → **SSH and GPG keys → New SSH key** → paste → Add.

```bash
ssh -T git@github.com                           # "Hi USERNAME!" aana chahiye
cd muse-deploy
git remote add origin git@github.com:USERNAME/muse-deploy.git
git push -u origin main
```

---

## 5. Push ke baad kya karna hai

1. Repo kholo → check karo `app/`, `muse/`, `DEPLOY.md`, `Dockerfile` sab dikh rahe hain
2. **Actions** tab → CI khud chalega (syntax check + docker build) — green hona chahiye
3. Deploy:
   - **Render:** New → Blueprint → repo → Apply (`render.yaml` auto)
   - **Railway:** New Project → Deploy from repo → volume `/data`
   - **VPS:** `git clone <repo> && cd muse-deploy && sudo bash deploy.sh`

Poora detail: [`DEPLOY.md`](../DEPLOY.md)

---

## 6. Common git errors

| Error | Fix |
|---|---|
| `Authentication failed` | PAT use karo (account password nahi), scope me `Contents: write` |
| `remote origin already exists` | `git remote set-url origin <URL>` |
| `src refspec main does not match` | `git branch -M main` phir push |
| `rejected — non-fast-forward` | `git pull --rebase origin main` phir push |
| `Permission denied (publickey)` | SSH key GitHub pe add nahi hui — `ssh -T git@github.com` se test |
| `Support for password authentication was removed` | PAT ya SSH use karo |
| Large file warning | `data/`, `*.zip`, `*.db` gitignored hain — `git status` check karo |

---

## 7. Repo me kya commit hota hai / kya nahi

**Commit hota hai:** `app/`, `muse/`, `scripts/`, `Dockerfile`, `docker-compose.yml`, `render.yaml`, `railway.json`, `fly.toml`, `Procfile`, `requirements.txt`, `config.yaml`, `deploy.sh`, docs, `.env.example`, CI.

**Kabhi commit nahi:** `.env` (asli keys), `data/` (SQLite DB), `accounts/` (sessions), `screens/` (screenshots), `logs/`, `*.zip`, `__pycache__`. Sab `.gitignore` me hai — `git status` me dikhna nahi chahiye.

> Commit karne se pehle ek baar: `git status --short` — agar `.env`, `data/`, `accounts/` dikhe to `.gitignore` kaam nahi kar raha, ruk jao.

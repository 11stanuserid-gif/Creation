#!/usr/bin/env bash
# ============================================================
#  push-to-github.sh — repo ko GitHub pe daalne wali ek command
#
#  Usage:
#    bash push-to-github.sh <REPO_URL> [branch]
#        example: bash push-to-github.sh https://github.com/USER/muse-deploy.git
#
#    bash push-to-github.sh --create <REPO_NAME> [--private|--public]
#        (gh CLI chahiye: repo khud ban jayega + push ho jayega)
#
#  Kya karta hai:
#    1. sensitive files gitignored hain ya nahi — check
#    2. git init (agar nahi hai) + commit
#    3. remote set + push
# ============================================================
set -euo pipefail

cd "$(dirname "$0")"

BRANCH="main"

c_g=$'\033[1;32m'; c_r=$'\033[1;31m'; c_y=$'\033[1;33m'; c_b=$'\033[1;36m'; c_0=$'\033[0m'
say()  { printf "\n${c_b}▸ %s${c_0}\n" "$*"; }
ok()   { printf "${c_g}✓ %s${c_0}\n" "$*"; }
warn() { printf "${c_y}! %s${c_0}\n" "$*"; }
die()  { printf "\n${c_r}✗ %s${c_0}\n" "$*" >&2; exit 1; }

command -v git >/dev/null 2>&1 || die "git install nahi hai. Pehle git install karo."

# ---------------------------------------------------------------- args
MODE="url"; REPO_URL=""; REPO_NAME=""; VISIBILITY="--private"

case "${1:-}" in
  ""|-h|--help)
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  --create)
    MODE="create"
    REPO_NAME="${2:-}"
    [ -n "$REPO_NAME" ] || die "repo naam do: --create <REPO_NAME>"
    shift 2
    for a in "$@"; do
      case "$a" in
        --private) VISIBILITY="--private" ;;
        --public)  VISIBILITY="--public" ;;
        *) die "unknown option: $a" ;;
      esac
    done
    ;;
  *)
    REPO_URL="$1"
    [ -n "${2:-}" ] && BRANCH="$2"
    ;;
esac

# ---------------------------------------------------------------- identity
if ! git config user.email >/dev/null 2>&1 || [ -z "$(git config user.email || true)" ]; then
  printf "Git author email (GitHub account ka email): "
  read -r GE
  [ -n "$GE" ] || die "email zaroori hai"
  git config user.email "$GE"
fi
if ! git config user.name >/dev/null 2>&1 || [ -z "$(git config user.name || true)" ]; then
  printf "Git author name (tumhara naam): "
  read -r GN
  [ -n "$GN" ] || GN="$(git config user.email | cut -d@ -f1)"
  git config user.name "$GN"
fi

# ---------------------------------------------------------------- git init
if [ ! -d .git ]; then
  say "git init"
  git init -q
  git branch -M "$BRANCH"
fi

# ---------------------------------------------------------------- safety check
say "Sensitive files check"
SENSITIVE=(".env" "data/app.db" "accounts" "logs" "screens")
LEAK=0
for p in "${SENSITIVE[@]}"; do
  if [ -e "$p" ]; then
    if git check-ignore -q "$p" 2>/dev/null; then
      ok "ignored: $p"
    else
      warn "NOT ignored: $p  ← ye commit ho jayega, ruk jao!"
      LEAK=1
    fi
  fi
done
if [ "$LEAK" = "1" ]; then
  die ".gitignore me add karo (ya file hatao) phir dobara chalao. Secrets commit nahi hone chahiye."
fi

# ---------------------------------------------------------------- commit
say "Files add + commit"
git add -A
if git diff --cached --quiet; then
  warn "koi change nahi — commit skip"
else
  git commit -q -m "Muse Deploy: Telegram bot + admin panel + bulk signup engine

- One-click deploy (Docker / VPS / Render / Railway / Fly.io)
- Admin panel: Chromium CDP, captcha keys, proxies, IMAP, run controls
- First-run wizard (terminal + /setup web page)
- Separate engine process, crash-safe
- CI: syntax check + docker build" 
  ok "commit ho gaya: $(git rev-parse --short HEAD)"
fi

# ---------------------------------------------------------------- repo create (gh)
if [ "$MODE" = "create" ]; then
  command -v gh >/dev/null 2>&1 || die "gh CLI nahi mila. Install karo: https://cli.github.com  (ya manual tarika use karo: bash push-to-github.sh <REPO_URL>)"
  gh auth status >/dev/null 2>&1 || die "pehle login karo: gh auth login"

  if git remote get-url origin >/dev/null 2>&1; then
    warn "origin already set: $(git remote get-url origin)"
  else
    say "GitHub pe repo bana raha hoon: $REPO_NAME ($VISIBILITY)"
    gh repo create "$REPO_NAME" "$VISIBILITY" --source=. --remote=origin --push
    ok "repo bana + push ho gaya"
    gh repo view --web >/dev/null 2>&1 || true
    echo
    echo "URL: $(git remote get-url origin)"
    exit 0
  fi
fi

[ -n "$REPO_URL" ] || die "repo URL do: bash push-to-github.sh https://github.com/USER/REPO.git"

# ---------------------------------------------------------------- remote + push
if git remote get-url origin >/dev/null 2>&1; then
  say "origin update: $REPO_URL"
  git remote set-url origin "$REPO_URL"
else
  say "origin add: $REPO_URL"
  git remote add origin "$REPO_URL"
fi

say "push → origin/$BRANCH"
if ! git push -u origin "$BRANCH"; then
  cat <<'EOF'

────────────────────────────────────────────
push fail hua. 90% cases me auth ka issue hota hai:

  • GitHub account PASSWORD kaam nahi karta
  • PAT (Personal Access Token) chahiye:
      GitHub → Settings → Developer settings →
      Personal access tokens → Fine-grained tokens
      Permissions: Contents = Read and write
  • username = GitHub username, password = PAT

Ya SSH use karo:
  ssh-keygen -t ed25519 -C "you@example.com"
  cat ~/.ssh/id_ed25519.pub     → GitHub → SSH keys → add
  git remote set-url origin git@github.com:USER/REPO.git
────────────────────────────────────────────
EOF
  exit 1
fi

ok "push ho gaya 🎉"
echo
echo "Repo : $REPO_URL"
echo "Ab deploy: DEPLOY.md dekho (Render blueprint / Railway / VPS one-command)"

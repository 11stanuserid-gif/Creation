#!/usr/bin/env bash
# ============================================================
#  One-command VPS deploy
#
#      bash deploy.sh
#
#  Jo karta hai:
#    1. docker + compose check (na ho to install)
#    2. image build
#    3. container start (port 8000, data /data pe permanent)
#    4. live logs dikhata hai
# ============================================================
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-8000}"
NAME="${NAME:-muse-deploy}"

say() { printf "\n\033[1;36m▸ %s\033[0m\n" "$*"; }
die() { printf "\n\033[1;31m✗ %s\033[0m\n" "$*" >&2; exit 1; }

# ---------------------------------------------------------------- docker
if ! command -v docker >/dev/null 2>&1; then
  say "Docker nahi mila — install kar raha hoon (2-3 min)"
  if command -v apt-get >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  elif command -v yum >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  else
    die "Ye OS auto-install support nahi karta. Docker manually install karo: https://docs.docker.com/engine/install/"
  fi
fi

if ! docker info >/dev/null 2>&1; then
  say "Docker daemon start kar raha hoon"
  systemctl enable --now docker 2>/dev/null || service docker start 2>/dev/null || true
  sleep 3
  docker info >/dev/null 2>&1 || die "Docker daemon start nahi hua (sudo me chalao: sudo bash deploy.sh)"
fi

# ---------------------------------------------------------------- compose
COMPOSE=""
if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE="docker-compose"
fi

mkdir -p data logs screens accounts

if [ -n "$COMPOSE" ]; then
  say "Build + start ($COMPOSE)"
  PORT="$PORT" $COMPOSE up -d --build
  say "Chal gaya — logs:"
  $COMPOSE logs -f --tail=60
else
  say "compose nahi mila — plain docker se chala raha hoon"
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker build -t "$NAME" .
  docker run -d --name "$NAME" --restart unless-stopped \
    -p "${PORT}:8000" \
    -v "$(pwd)/data:/data" \
    -v "$(pwd)/logs:/app/logs" \
    -v "$(pwd)/screens:/app/screens" \
    -v "$(pwd)/accounts:/app/accounts" \
    -e PORT=8000 -e NO_WIZARD=1 -e APP_DATA_DIR=/data \
    "$NAME"
  say "Chal gaya — logs:"
  docker logs -f --tail=60 "$NAME"
fi

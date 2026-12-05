#!/bin/bash
# Cabana Agent Engine, offline mode (no API keys needed).
# Double-click in Finder, or run: ./start-offline.command
cd "$(dirname "$0")" || exit 1
set -o pipefail

say() { printf "\n\033[1m==> %s\033[0m\n" "$1"; }
rand() { openssl rand -base64 48 | tr -d '/+=\n' | cut -c1-"$1"; }
env_get() { grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- | sed 's/[[:space:]]*#.*$//'; }
env_set() {  # replace KEY=... in .env, or append it
  if grep -qE "^$1=" .env; then
    awk -v k="$1" -v v="$2" 'BEGIN{FS=OFS="="} $1==k{print k"="v; next} {print}' .env > .env.tmp && mv .env.tmp .env
  else
    printf "%s=%s\n" "$1" "$2" >> .env
  fi
}

# First run: create .env. Older copies used ADMIN_TOKEN; switch them to email + password accounts.
if [ ! -f .env ]; then
  say "Creating .env (offline mode, random secret key and admin password)"
  cp .env.example .env
  env_set SECRET_KEY "$(rand 64)"
  env_set ADMIN_PASSWORD "$(rand 20)"
  env_set LLM_PROVIDER offline
  env_set EMBEDDING_PROVIDER local
fi
if [ -z "$(env_get SECRET_KEY)" ] || [ "$(env_get SECRET_KEY)" = "change-me-to-a-long-random-string" ]; then env_set SECRET_KEY "$(rand 64)"; fi
if [ -z "$(env_get ADMIN_EMAIL)" ]; then env_set ADMIN_EMAIL admin@cabana.local; fi
if [ -z "$(env_get ADMIN_PASSWORD)" ] || [ "$(env_get ADMIN_PASSWORD)" = "change-me-please" ]; then env_set ADMIN_PASSWORD "$(rand 20)"; fi
grep -v '^ADMIN_TOKEN=' .env > .env.tmp && mv .env.tmp .env
chmod 600 .env

if ! docker info >/dev/null 2>&1; then
  say "Starting Docker Desktop..."
  open -a "Docker Desktop" 2>/dev/null || open -a Docker
  for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
  docker info >/dev/null 2>&1 || { echo "Docker did not start. Open Docker Desktop and run this again."; read -r -p "Press Enter to close"; exit 1; }
fi

# Free this project's own ports from any earlier run (data volume is kept).
docker compose down >/dev/null 2>&1

# Pick the first free host port at or above the default, so other projects can keep theirs.
in_use() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }
free_port() { local p=$1; while in_use "$p"; do p=$((p + 1)); done; echo "$p"; }
export API_PORT=$(free_port 8000) PG_PORT=$(free_port 5432) REDIS_PORT=$(free_port 6379)
echo "Ports: api $API_PORT, postgres $PG_PORT, redis $REDIS_PORT"
printf "API_PORT=%s\nPG_PORT=%s\nREDIS_PORT=%s\n" "$API_PORT" "$PG_PORT" "$REDIS_PORT" > .ports

say "Building and starting api, 2 workers, postgres, redis (first build takes a few minutes)"
docker compose up --build -d || { read -r -p "docker compose failed. Press Enter to close"; exit 1; }

say "Waiting for the API"
for _ in $(seq 1 60); do curl -sf localhost:$API_PORT/healthz >/dev/null && break; sleep 2; done
curl -s localhost:$API_PORT/healthz; echo

say "Seeding 15 fictional roles and 3 sample engineers"
docker compose exec -T api python seed/seed.py --engineers | tail -3

say "Smoke test"
docker compose exec -T api python scripts/smoke_test.py | tee smoke-output.txt | tail -12

say "Your real GitHub profile (Dhyan118): enrich + match"
docker compose exec -T api python scripts/smoke_test.py --github Dhyan118 2>&1 | sed -n '/Engineer Dhyan118/,$p' | head -14

say "Unit tests"
docker compose exec -T api pytest -q | tail -3

say "Done. Open http://localhost:$API_PORT and sign in with:"
echo "    Email:    $(env_get ADMIN_EMAIL)"
echo "    Password: $(env_get ADMIN_PASSWORD)"
echo "    (change it on the Account page; add people with: make user EMAIL=name@company.com)"
open "http://localhost:$API_PORT/login"
echo
echo "Stop later (in this folder):  docker compose down     (wipe data: docker compose down -v)"
read -r -p "Press Enter to close this window"

#!/usr/bin/env bash
# Local dev run without Docker: PostgreSQL service + FastAPI :8000 + Vite :5173.
#
#   bash dev.sh
#
# Ctrl+C stops the backend and the Vite server. Postgres keeps running as a
# Windows service (that is where all data lives: C:\Program Files\PostgreSQL\16\data).
set -euo pipefail
cd "$(dirname "$0")"

PGBIN="/c/Program Files/PostgreSQL/16/bin"
PY=".venv/Scripts/python.exe"

# 1. Postgres — auto-starts at boot, so this only matters after a manual stop.
if ! "$PGBIN/pg_isready" -h 127.0.0.1 -p 5432 -q; then
  echo "Postgres is down; starting the service (needs an elevated shell) ..."
  net start postgresql-x64-16
  "$PGBIN/pg_isready" -h 127.0.0.1 -p 5432
fi

[ -x "$PY" ] || { echo "missing .venv — create it with:"; \
  echo "  python3.13 -m venv .venv && ./.venv/Scripts/python.exe -m pip install -r backend/requirements.txt"; exit 1; }
[ -d frontend/node_modules ] || { echo "missing frontend deps — run: (cd frontend && npm install --no-package-lock)"; exit 1; }

# 2. Local Antigravity CLI runner (when `agy` is installed on this machine).
# Passes the deny list per-call via `agy --settings` (JN_AGY_SESSION_SETTINGS=1)
# so your personal ~/.gemini/antigravity-cli/settings.json is never overwritten.
AGY_RUNNER=""
if command -v agy >/dev/null 2>&1; then
  export JN_ANTIGRAVITY_RUNNER_URL="${JN_ANTIGRAVITY_RUNNER_URL:-http://127.0.0.1:8001}"
  JN_RUNNER_PROVIDER=antigravity_cli JN_AGY_SESSION_SETTINGS=1 \
    "$PY" -m uvicorn backend.cli_runner.server:app --host 127.0.0.1 --port 8001 &
  AGY_RUNNER=$!
fi

# 3. Backend and frontend (HMR).
# Do NOT pass --reload on Windows: uvicorn --reload sets WindowsSelectorEventLoopPolicy,
# which lacks asyncio.create_subprocess_exec and breaks Playwright (PDF export, scraping).
# Ctrl+C stops all processes; one dying on its own does NOT take the others down — a backend
# restart must not leave a live tab with a dead dashboard (the Shell then reads
# "Backend unreachable" until the page is reloaded).
"$PY" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
BACK=$!
( cd frontend && npm run dev -- --host 127.0.0.1 --port 5173 ) &
FRONT=$!
trap 'kill "$BACK" "$FRONT" ${AGY_RUNNER:+"$AGY_RUNNER"} 2>/dev/null; wait 2>/dev/null' INT TERM

echo
echo "  dashboard  http://127.0.0.1:5173   (Vite, proxies /api -> :8000)"
echo "  API        http://127.0.0.1:8000/health"
if [ -n "$AGY_RUNNER" ]; then
  echo "  agy runner http://127.0.0.1:8001/health"
fi
echo
wait "$BACK" "$FRONT" ${AGY_RUNNER:+"$AGY_RUNNER"}

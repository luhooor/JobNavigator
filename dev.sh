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

# 2. Backend (reloads on .py changes) and frontend (HMR).
# Ctrl+C stops both; one dying on its own does NOT take the other down — a backend
# restart must not leave a live tab with a dead dashboard (the Shell then reads
# "Backend unreachable" until the page is reloaded).
"$PY" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload &
BACK=$!
( cd frontend && npm run dev -- --host 127.0.0.1 --port 5173 ) &
FRONT=$!
trap 'kill "$BACK" "$FRONT" 2>/dev/null; wait 2>/dev/null' INT TERM

echo
echo "  dashboard  http://127.0.0.1:5173   (Vite, proxies /api -> :8000)"
echo "  API        http://127.0.0.1:8000/health"
echo
wait "$BACK" "$FRONT"

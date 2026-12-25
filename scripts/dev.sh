#!/usr/bin/env bash
# Start API (8106), voice (8206) and web (3106) without Docker (macOS/Linux/Git Bash).
set -e
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
(cd backend && ../$PY -m uvicorn callpilot.api.main:app --port 8106) &
(cd backend && ../$PY -m uvicorn callpilot.voice.server:app --port 8206) &
(cd web && npm run dev) &
trap 'kill 0' EXIT
wait

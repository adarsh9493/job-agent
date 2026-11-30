#!/bin/sh
set -e
cd "$(dirname "$0")"
if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
else
  PY="python3"
fi
PORT="${JOB_AGENT_UI_PORT:-8765}"
( sleep 1; open "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || true ) &
"$PY" scripts/ui/server.py

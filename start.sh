#!/usr/bin/env bash
# Starts Singeasy for this computer and for phones on the same Wi-Fi. Stop it with Ctrl+C.
# With --only-here nothing outside this computer can open it.
set -euo pipefail
cd "$(dirname "$0")"
port="${PORT:-8091}"
host=0.0.0.0
[ "${1:-}" = "--only-here" ] && host=127.0.0.1

(cd server && uv sync -q --no-dev && .venv/bin/homr --init >/dev/null 2>&1)
[ -d web/node_modules ] || npm --prefix web ci
if [ ! -d web/dist ] || [ -n "$(find web/src web/public web/index.html -newer web/dist -print -quit)" ]; then
  npm --prefix web run build
fi

echo "On this computer: http://localhost:$port"
[ "$host" = 0.0.0.0 ] && echo "On your phone:    http://$(ip route get 1.1.1.1 | grep -oP 'src \K\S+'):$port"
cd server && exec .venv/bin/uvicorn app:app --host "$host" --port "$port" --log-level warning

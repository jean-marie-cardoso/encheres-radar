#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${APP_PORT:-8010}"

cd "$ROOT_DIR"
mkdir -p logs run data

exec 9>run/start.lock
flock -n 9 || exit 0

if [[ -f run/web.pid ]]; then
  pid="$(cat run/web.pid)"
  if kill -0 "$pid" 2>/dev/null; then
    exit 0
  fi
  rm -f run/web.pid
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

export PYTHONPATH="$ROOT_DIR/.packages${PYTHONPATH:+:$PYTHONPATH}"

nohup python3 -m uvicorn app.main:app \
  --host 127.0.0.1 \
  --port "$PORT" \
  --proxy-headers \
  --forwarded-allow-ips='*' \
  >>logs/web.log 2>&1 </dev/null 9>&- &

pid=$!
printf '%s\n' "$pid" >run/web.pid
sleep 2
kill -0 "$pid"

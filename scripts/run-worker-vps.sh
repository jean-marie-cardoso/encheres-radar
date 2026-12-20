#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
mkdir -p logs run data

exec 9>run/worker-start.lock
flock -n 9 || exit 0

if [[ -f run/worker.pid ]]; then
  pid="$(cat run/worker.pid)"
  if kill -0 "$pid" 2>/dev/null; then
    exit 0
  fi
  rm -f run/worker.pid
fi

set -a
# shellcheck disable=SC1091
source .env
set +a
export PYTHONPATH="$ROOT_DIR/.packages${PYTHONPATH:+:$PYTHONPATH}"

nohup python3 -m app.worker >>logs/worker.log 2>&1 </dev/null 9>&- &
pid=$!
printf '%s\n' "$pid" >run/worker.pid
sleep 2
kill -0 "$pid"

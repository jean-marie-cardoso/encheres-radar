#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f run/tunnel.pid ]]; then
  exit 0
fi

pid="$(cat run/tunnel.pid)"
if kill -0 "$pid" 2>/dev/null; then
  kill "$pid"
fi
rm -f run/tunnel.pid run/public-url

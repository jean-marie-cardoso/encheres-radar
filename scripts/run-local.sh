#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# Les chemins locaux remplacent ceux du conteneur Docker, tout en laissant
# Uvicorn charger les autres réglages depuis .env lorsqu'il existe.
export DATABASE_URL="${DATABASE_URL:-sqlite:///$(pwd)/data/auctions.db}"
export SOURCE_CONFIG_PATH="${SOURCE_CONFIG_PATH:-$(pwd)/config/sources.json}"
export SITE_BASE_URL="${SITE_BASE_URL:-http://127.0.0.1:8010}"
export INGEST_LOCK_PATH="${INGEST_LOCK_PATH:-$(pwd)/data/ingestion.lock}"

uvicorn_args=(app.main:app --host 127.0.0.1 --port 8010 --reload)
if [[ -f .env ]]; then
  uvicorn_args+=(--env-file .env)
fi

uvicorn "${uvicorn_args[@]}"

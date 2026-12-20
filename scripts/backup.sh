#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p backups run

exec 9>run/backup.lock
if ! flock -n 9; then
  echo "Une sauvegarde est déjà en cours." >&2
  exit 1
fi

stamp="$(date +%Y-%m-%d_%H-%M-%S)"
remote_name="auctions-${stamp}.db"
local_path="backups/${remote_name}"

if [[ -x /usr/local/sbin/radar-runtime-root ]]; then
  if ! sudo -n /usr/local/sbin/radar-runtime-root backup > "$local_path"; then
    rm -f "$local_path"
    echo "Echec de la sauvegarde. Anciennes archives conservees." >&2
    exit 1
  fi
else
container_id="$(docker compose ps -q web)"
if [[ -z "$container_id" ]]; then
  echo "Le conteneur web n'est pas démarré." >&2
  exit 1
fi

docker compose exec -T web python - "$remote_name" <<'PY'
import sqlite3
import sys
from pathlib import Path

name = Path(sys.argv[1]).name
source = sqlite3.connect('/data/auctions.db')
target = sqlite3.connect(f'/data/{name}')
try:
    source.backup(target)
finally:
    target.close()
    source.close()
PY

docker cp "${container_id}:/data/${remote_name}" "$local_path"
docker compose exec -T web python - "$remote_name" <<'PY'
import sys
from pathlib import Path
Path('/data', Path(sys.argv[1]).name).unlink(missing_ok=True)
PY
fi

gzip -9 "$local_path"
gzip -t "${local_path}.gz"
(cd backups && sha256sum "${remote_name}.gz" > "${remote_name}.gz.sha256")
./scripts/verify-backup.sh "${local_path}.gz"

retention_days="${BACKUP_RETENTION_DAYS:-30}"
if [[ "$retention_days" =~ ^[0-9]+$ ]] && (( retention_days >= 7 )); then
  find backups -maxdepth 1 -type f -name 'auctions-*.db.gz' -mtime "+${retention_days}" -delete
  find backups -maxdepth 1 -type f -name 'auctions-*.db.gz.sha256' -mtime "+${retention_days}" -delete
fi
echo "Sauvegarde créée : ${local_path}.gz"

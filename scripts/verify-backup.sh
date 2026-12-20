#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

archive="${1:-}"
if [[ -z "$archive" ]]; then
  archive="$(find backups -maxdepth 1 -type f -name 'auctions-*.db.gz' -print | sort | tail -n 1)"
fi
if [[ -z "$archive" || ! -f "$archive" ]]; then
  echo "Aucune sauvegarde à vérifier." >&2
  exit 1
fi
case "$archive" in
  backups/auctions-*.db.gz) ;;
  *) echo "Chemin de sauvegarde refusé : $archive" >&2; exit 1 ;;
esac

checksum_file="${archive}.sha256"
if [[ -f "$checksum_file" ]]; then
  (cd backups && sha256sum -c "$(basename "$checksum_file")")
fi
gzip -t "$archive"

restore_dir="$(mktemp -d)"
trap 'rm -rf "$restore_dir"' EXIT
gzip -cd "$archive" > "$restore_dir/restored.db"

python3 - "$restore_dir/restored.db" <<'PY'
import sqlite3
import sys

database = sys.argv[1]
connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
try:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"Intégrité SQLite invalide : {integrity}")
    tables = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    required = {"auctions", "auction_listings", "source_runs"}
    missing = sorted(required - tables)
    if missing:
        raise SystemExit(f"Tables manquantes : {', '.join(missing)}")
    auctions = connection.execute("SELECT COUNT(*) FROM auctions").fetchone()[0]
    listings = connection.execute("SELECT COUNT(*) FROM auction_listings").fetchone()[0]
finally:
    connection.close()

print(f"Restauration testée : intégrité OK, {auctions} ventes, {listings} références.")
PY

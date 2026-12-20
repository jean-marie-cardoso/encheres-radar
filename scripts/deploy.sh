#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker n'est pas installé ou n'est pas accessible." >&2
  exit 1
fi

if [[ ! -f .env ]]; then
  cp .env.example .env
  secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(36))')"
  python3 - "$secret" <<'PY'
import sys
from pathlib import Path
path = Path('.env')
text = path.read_text(encoding='utf-8')
text = text.replace('ADMIN_TOKEN=remplacez-par-un-secret-long-et-aleatoire', f'ADMIN_TOKEN={sys.argv[1]}')
path.write_text(text, encoding='utf-8')
PY
  echo "Le fichier .env a été créé avec un jeton administrateur aléatoire."
  echo "Modifiez le domaine, le courriel et l'éditeur dans .env, puis relancez ce script."
  exit 1
fi

python3 <<'PY'
from pathlib import Path

def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values

values = parse_env(Path('.env'))
token = values.get('ADMIN_TOKEN', '')
if len(token) < 24 or token in {'change-me', 'remplacez-par-un-secret-long-et-aleatoire'}:
    raise SystemExit('ADMIN_TOKEN doit être remplacé par un secret aléatoire d’au moins 24 caractères.')
if values.get('ADS_ENABLED', '').lower() in {'1', 'true', 'yes', 'on'}:
    required = ['CMP_SCRIPT_URL', 'ADSENSE_CLIENT', 'ADS_TXT_LINE']
    missing = [name for name in required if not values.get(name)]
    if missing:
        raise SystemExit('Publicité activée mais paramètres manquants : ' + ', '.join(missing))
PY

mkdir -p backups
docker_command=(docker)
if ! docker info >/dev/null 2>&1; then
  echo "Le deploiement demande votre mot de passe administrateur."
  sudo -v
  docker_command=(sudo docker)
fi
"${docker_command[@]}" compose config >/dev/null
"${docker_command[@]}" compose pull --ignore-buildable || true
"${docker_command[@]}" compose up -d --build
"${docker_command[@]}" compose ps

echo
echo "Test local :"
curl -fsS http://127.0.0.1:8010/api/health && echo

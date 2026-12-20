#!/usr/bin/env bash
set -euo pipefail

cat >&2 <<'EOF'
Le Quick Tunnel temporaire est désactivé.
Enchères Radar utilise le tunnel Cloudflare nommé « encheres-radar » dans Docker.
Vérification : docker ps --filter name=encheres-radar-tunnel
EOF

exit 1

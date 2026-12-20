#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATUS_PATH = ROOT / "run" / "monitor-status.json"
MAX_INGESTION_AGE_SECONDS = 4 * 60 * 60
MAX_BACKUP_AGE_SECONDS = 36 * 60 * 60
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "https://encheresradar.fr").rstrip("/")


def now() -> datetime:
    return datetime.now(timezone.utc)


def command(*args: str) -> str:
    result = subprocess.run(
        list(args), cwd=ROOT, check=True, capture_output=True, text=True, timeout=20
    )
    return result.stdout.strip()


def http_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "EncheresRadarMonitor/1.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}")
        return json.load(response)


def http_status(url: str) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "EncheresRadarMonitor/1.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.status


def parse_date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def add(checks: list[dict], key: str, label: str, status: str, message: str) -> None:
    checks.append({"key": key, "label": label, "status": status, "message": message})


def container_check(checks: list[dict], service: str, label: str, require_health: bool = False) -> None:
    try:
        if Path('/usr/local/sbin/radar-runtime-root').is_file():
            states = json.loads(command('/usr/bin/sudo', '-n', '/usr/local/sbin/radar-runtime-root', 'status'))
            state = states.get(f'encheres-radar-{service}-1', {})
            valid = state.get('running') is True and (not require_health or state.get('health') == 'healthy')
            add(checks, service, label, 'ok' if valid else 'error', f"running={state.get('running')}, sante={state.get('health')}")
            return
        container_id = command("docker", "compose", "ps", "-q", service)
        if not container_id:
            raise RuntimeError("conteneur absent")
        state = command(
            "docker", "inspect", "--format",
            "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
            container_id,
        )
        running, health = state.split("|", 1)
        valid = running == "running" and (not require_health or health == "healthy")
        add(checks, service, label, "ok" if valid else "error", f"{running}, santé {health}")
    except Exception as exc:
        add(checks, service, label, "error", str(exc))


def main() -> int:
    checks: list[dict] = []
    container_check(checks, "web", "Application Docker", require_health=True)
    container_check(checks, "worker", "Collecteur Docker")

    try:
        health = http_json("http://127.0.0.1:8010/api/health")
        ingestion_date = parse_date(health["last_ingestion_at"])
        age = int((now() - ingestion_date).total_seconds())
        ingestion_ok = health.get("last_ingestion_status") in {"success", "running"} and age <= MAX_INGESTION_AGE_SECONDS
        add(
            checks, "ingestion", "Dernière collecte", "ok" if ingestion_ok else "error",
            f"il y a {max(0, age // 60)} min, état {health.get('last_ingestion_status', 'inconnu')}",
        )
    except Exception as exc:
        add(checks, "ingestion", "Dernière collecte", "error", str(exc))

    backups = sorted((ROOT / "backups").glob("auctions-*.db.gz"), key=lambda path: path.stat().st_mtime)
    if backups:
        age = int(now().timestamp() - backups[-1].stat().st_mtime)
        add(
            checks, "backup", "Dernière sauvegarde", "ok" if age <= MAX_BACKUP_AGE_SECONDS else "error",
            f"il y a {max(0, age // 3600)} h",
        )
    else:
        add(checks, "backup", "Dernière sauvegarde", "error", "aucune sauvegarde trouvée")

    try:
        public_url = PUBLIC_SITE_URL
        if not public_url.startswith("https://"):
            raise RuntimeError("adresse publique absente")
        status = http_status(public_url)
        add(checks, "public", "Accès public", "ok" if status == 200 else "error", f"HTTP {status}")
    except Exception as exc:
        add(checks, "public", "Accès public", "error", str(exc))

    payload = {
        "status": "ok" if all(item["status"] == "ok" for item in checks) else "error",
        "checked_at": now().isoformat(),
        "checks": checks,
    }
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATUS_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(STATUS_PATH)
    print(f"{payload['checked_at']} surveillance={payload['status']} " + ", ".join(
        f"{item['key']}:{item['status']}" for item in checks
    ))
    return 0 if payload["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = ROOT / "data" / "test.db"
TEST_LOCK = ROOT / "data" / "test-ingestion.lock"
(ROOT / "data").mkdir(parents=True, exist_ok=True)
for suffix in ("", "-wal", "-shm"):
    try:
        Path(str(TEST_DB) + suffix).unlink()
    except FileNotFoundError:
        pass

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["SOURCE_CONFIG_PATH"] = str(ROOT / "tests" / "fixtures" / "sources.json")
os.environ["INGEST_LOCK_PATH"] = str(TEST_LOCK)
os.environ["SITE_BASE_URL"] = "http://testserver"
os.environ["SEED_DEMO"] = "true"
os.environ["ADMIN_TOKEN"] = "test-admin-token-0123456789abcdef"
os.environ["DEBUG"] = "true"

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    site_name: str
    site_tagline: str
    site_description: str
    base_url: str
    contact_email: str
    publisher_name: str
    database_url: str
    source_config_path: Path
    seed_demo: bool
    ingest_interval_minutes: int
    source_alert_failure_threshold: int
    alert_email_enabled: bool
    alert_email_to: str
    alert_email_from: str
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    smtp_security: str
    scraper_user_agent: str
    scraper_timeout_seconds: int
    max_pages_per_source: int
    admin_token: str
    debug: bool
    ads_enabled: bool
    adsense_client: str
    adsense_slot_header: str
    adsense_slot_feed: str
    adsense_slot_sidebar: str
    adsense_slot_detail: str
    ads_txt_line: str
    cmp_script_url: str
    allow_remote_images: bool
    items_per_page: int
    default_event_duration_hours: int
    ingest_lock_path: Path
    monitor_status_path: Path
    public_email_alerts_enabled: bool = False
    public_email_alerts_from: str = ""
    datatourisme_api_key: str = ""
    brocante_ingest_interval_minutes: int = 360


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    root = Path(__file__).resolve().parent.parent
    return Settings(
        site_name=os.getenv("SITE_NAME", "Enchères Radar"),
        site_tagline=os.getenv(
            "SITE_TAGLINE", "Les ventes aux enchères, réunies au même endroit."
        ),
        site_description=os.getenv(
            "SITE_DESCRIPTION",
            "Moteur de recherche indépendant des ventes aux enchères en ligne, en salle et hybrides en France.",
        ),
        base_url=os.getenv("SITE_BASE_URL", "http://localhost:8010").rstrip("/"),
        contact_email=os.getenv("CONTACT_EMAIL", "contact@example.fr"),
        publisher_name=os.getenv("PUBLISHER_NAME", "Cardoso Jean-Marie"),
        database_url=os.getenv("DATABASE_URL", "sqlite:////data/auctions.db"),
        source_config_path=Path(
            os.getenv("SOURCE_CONFIG_PATH", str(root / "config" / "sources.json"))
        ),
        seed_demo=_bool("SEED_DEMO", False),
        ingest_interval_minutes=max(5, _int("INGEST_INTERVAL_MINUTES", 60)),
        source_alert_failure_threshold=max(2, _int("SOURCE_ALERT_FAILURE_THRESHOLD", 2)),
        alert_email_enabled=_bool("ALERT_EMAIL_ENABLED", False),
        alert_email_to=os.getenv("ALERT_EMAIL_TO", ""),
        alert_email_from=os.getenv("ALERT_EMAIL_FROM", ""),
        public_email_alerts_enabled=_bool("PUBLIC_EMAIL_ALERTS_ENABLED", False),
        public_email_alerts_from=os.getenv("PUBLIC_EMAIL_ALERTS_FROM", ""),
        smtp_host=os.getenv("SMTP_HOST", ""),
        smtp_port=max(1, min(65535, _int("SMTP_PORT", 587))),
        smtp_username=os.getenv("SMTP_USERNAME", ""),
        smtp_password=os.getenv("SMTP_PASSWORD", ""),
        smtp_security=os.getenv("SMTP_SECURITY", "starttls").strip().lower(),
        scraper_user_agent=os.getenv(
            "SCRAPER_USER_AGENT",
            "EncheresRadarBot/1.0 (+https://example.fr/sources; contact@example.fr)",
        ),
        scraper_timeout_seconds=max(5, _int("SCRAPER_TIMEOUT_SECONDS", 20)),
        max_pages_per_source=max(1, _int("MAX_PAGES_PER_SOURCE", 20)),
        admin_token=os.getenv("ADMIN_TOKEN", "change-me"),
        debug=_bool("DEBUG", False),
        ads_enabled=_bool("ADS_ENABLED", False),
        adsense_client=os.getenv("ADSENSE_CLIENT", ""),
        adsense_slot_header=os.getenv("ADSENSE_SLOT_HEADER", ""),
        adsense_slot_feed=os.getenv("ADSENSE_SLOT_FEED", ""),
        adsense_slot_sidebar=os.getenv("ADSENSE_SLOT_SIDEBAR", ""),
        adsense_slot_detail=os.getenv("ADSENSE_SLOT_DETAIL", ""),
        ads_txt_line=os.getenv("ADS_TXT_LINE", ""),
        cmp_script_url=os.getenv("CMP_SCRIPT_URL", ""),
        allow_remote_images=_bool("ALLOW_REMOTE_IMAGES", False),
        items_per_page=max(6, min(60, _int("ITEMS_PER_PAGE", 18))),
        default_event_duration_hours=max(1, min(720, _int("DEFAULT_EVENT_DURATION_HOURS", 24))),
        ingest_lock_path=Path(os.getenv("INGEST_LOCK_PATH", "/data/ingestion.lock")),
        monitor_status_path=Path(os.getenv("MONITOR_STATUS_PATH", "/run/encheres-radar-monitor/monitor-status.json")),
        datatourisme_api_key=os.getenv("DATATOURISME_API_KEY", "").strip(),
        brocante_ingest_interval_minutes=max(60, _int("BROCANTE_INGEST_INTERVAL_MINUTES", 360)),
    )

"""Source precision, shared by ingestion, HTML, API and calendar exports."""
from datetime import datetime, time, timedelta
import re

from app.utils import ensure_utc, format_fr_datetime, to_paris


def has_explicit_time(value) -> bool:
    if isinstance(value, datetime):
        return True
    return bool(re.search(r"(?:\b|T)\d{1,2}(?::\d{2}|\s*[hH](?:\s*\d{1,2})?\b)", str(value or "")))


def date_role(text: str, configured: str = "") -> str:
    if configured in {"start", "closing"}:
        return configured
    if re.search(r"jusqu['’]?\s*(?:au|à)|cl[ôo]ture|fin de (?:la )?vente", text, re.I):
        return "closing"
    return "date"


def display_date(value, known: bool) -> str:
    formatted = format_fr_datetime(value)
    return formatted if known else formatted.split(" à ", 1)[0] + " · heure à confirmer"


def structured_date(value, known: bool) -> str:
    return ensure_utc(value).isoformat() if known else to_paris(value).date().isoformat()


def date_label(auction) -> str:
    return {"start": "Début", "closing": "Clôture"}.get(auction.date_role, "Date annoncée")


def day_end(value):
    local = to_paris(value)
    tomorrow = datetime.combine(local.date() + timedelta(days=1), time.min, local.tzinfo)
    return ensure_utc(tomorrow) - timedelta(microseconds=1)

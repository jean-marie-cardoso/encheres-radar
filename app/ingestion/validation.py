from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import unquote_plus, urlparse

from app.ingestion.types import AuctionPayload
from app.utils import to_paris


_FRENCH_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
    "décembre": 12,
}
_MONTH_PATTERN = "|".join(sorted(_FRENCH_MONTHS, key=len, reverse=True))
_FRENCH_DATE_PATTERN = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:er)?[\s_\-/]+({_MONTH_PATTERN})[\s_\-/]+(20\d{{2}})(?!\d)",
    re.IGNORECASE,
)
_ISO_DATE_PATTERN = re.compile(
    r"(?<!\d)(20\d{2})[\s_\-/]+(\d{1,2})[\s_\-/]+(\d{1,2})(?!\d)"
)


@dataclass(frozen=True, slots=True)
class PayloadValidationIssue:
    code: str
    message: str
    url_date: date
    severity: str = "block"


def extract_explicit_url_dates(url: str) -> set[date]:
    """Extrait seulement les dates complètes et explicites d'une URL."""
    parsed = urlparse(url)
    text = unquote_plus(" ".join((parsed.path, parsed.query, parsed.fragment)))
    dates: set[date] = set()
    for match in _FRENCH_DATE_PATTERN.finditer(text):
        try:
            dates.add(date(int(match.group(3)), _FRENCH_MONTHS[match.group(2).lower()], int(match.group(1))))
        except ValueError:
            continue
    for match in _ISO_DATE_PATTERN.finditer(text):
        try:
            dates.add(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            continue
    return dates


def validate_payload_source_date(payload: AuctionPayload, source: dict) -> PayloadValidationIssue | None:
    if payload.end_at and not payload.end_is_estimated:
        end = to_paris(payload.end_at)
        start = to_paris(payload.start_at)
        if end.date() < start.date() or (payload.start_time_known and payload.end_time_known and end < start):
            return PayloadValidationIssue("invalid_date_range", "La fin précède le début.", end.date())
        # Une divergence documentée ne bloque que la période concernée.
        for conflict in source.get("date_conflicts", []):
            if (payload.source_url == conflict["url"] and end.date().isoformat() == conflict["end"]
                    and start.date().isoformat() == conflict["start"]):
                return PayloadValidationIssue("date_conflict", conflict["reason"], end.date())
    if str(source.get("source_url_date_policy", "block")).lower() == "ignore":
        return None
    url_dates = extract_explicit_url_dates(payload.source_url)
    if not url_dates:
        return None
    sale_date = to_paris(payload.start_at).date()
    tolerance = max(0, min(31, int(source.get("source_url_date_tolerance_days", 1))))
    closest = min(url_dates, key=lambda candidate: abs((candidate - sale_date).days))
    difference = abs((closest - sale_date).days)
    if difference <= tolerance:
        return None
    return PayloadValidationIssue(
        code="source_url_date_mismatch",
        url_date=closest,
        message=(
            f"Date de vente {sale_date.isoformat()} mais date {closest.isoformat()} "
            f"détectée dans l'URL source ({difference} jours d'écart)."
        ),
    )

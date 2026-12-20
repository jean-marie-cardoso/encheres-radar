from __future__ import annotations

import hashlib
import logging
import re
from html import unescape
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import BrocanteEvent, BrocanteListing, SourceRun
from app.publication import content_state
from app.utils import PARIS, ensure_utc, infer_french_region, normalize_text, parse_datetime, slugify, utcnow

logger = logging.getLogger(__name__)
API_URL = "https://api.datatourisme.fr/v1/catalog"
SOURCE_KEY = "datatourisme-brocantes"
SOURCE_NAME = "DATAtourisme"
TYPE_LABELS = {"BricABrac": "brocante", "GarageSale": "vide-grenier"}
WEEKDAYS = {
    "monday": 0, "lundi": 0, "tuesday": 1, "mardi": 1,
    "wednesday": 2, "mercredi": 2, "thursday": 3, "jeudi": 3,
    "friday": 4, "vendredi": 4, "saturday": 5, "samedi": 5,
    "sunday": 6, "dimanche": 6,
}


def _localized(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, dict):
        for key in ("fr", "@fr", "label", "name", "value"):
            result = _localized(value.get(key))
            if result:
                return result
        for item in value.values():
            result = _localized(item)
            if result:
                return result
    if isinstance(value, list):
        for item in value:
            result = _localized(item)
            if result:
                return result
    return ""


def _clean_text(value: str, limit: int) -> str:
    # Some producers send HTML escaped twice. Strip markup before rendering
    # or using the text to classify an event; never execute source HTML.
    for _ in range(3):
        decoded = unescape(value)
        if decoded == value:
            break
        value = decoded
    if re.search(r"</?[A-Za-z][^>]*>", value):
        soup = BeautifulSoup(value, "html.parser")
        for node in soup.select("script, style, iframe"):
            node.decompose()
        value = soup.get_text(" ", strip=True)
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    shortened = text[: limit + 1].rsplit(" ", 1)[0]
    return f"{shortened.rstrip('.,;:')}…"


def _text_values(value: Any) -> list[str]:
    values: list[str] = []
    if isinstance(value, str):
        if value.strip():
            values.append(value.strip())
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        values.append(str(value))
    elif isinstance(value, list):
        for item in value:
            values.extend(_text_values(item))
    return list(dict.fromkeys(values))


def _find(value: Any, *wanted: str) -> Any:
    wanted_lower = {key.lower() for key in wanted}
    if isinstance(value, dict):
        for key, item in value.items():
            if key.rsplit(":", 1)[-1].lower() in wanted_lower and item not in (None, "", [], {}):
                return item
        for item in value.values():
            result = _find(item, *wanted)
            if result not in (None, "", [], {}):
                return result
    elif isinstance(value, list):
        for item in value:
            result = _find(item, *wanted)
            if result not in (None, "", [], {}):
                return result
    return None


def _items(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("objects", "data", "items", "results", "content"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _event_type(item: dict, requested_type: str) -> str:
    title = normalize_text(_localized(item.get("label") or item.get("name")))
    if "braderie" in title:
        return "braderie"
    raw = str(item.get("type") or item.get("@type") or requested_type)
    for ontology_type, label in TYPE_LABELS.items():
        if ontology_type.lower() in raw.lower():
            return label
    return TYPE_LABELS[requested_type]


def _relevant_event(title: str, description: str) -> bool:
    """A supplier category alone is not enough to publish an unrelated event."""
    text = normalize_text(title + " " + description)
    return bool(re.search(
        r"\b(brocantes?|broc|bric a brac|vide (?:greniers?|maisons?|dressings?|armoires?|poussettes?)|"
        r"braderies?|rederies?|foires? a tout|puces|antiquaires?|antiquites|trocs?|donneries?|recycleries?|ressourceries?|"
        r"bourses?|(?:marche|foire|salon) (?:aux?|des?|du) (?:livres?|jouets?|collections?|disques))\b", text
    ))


def _recurrence_rule(text: str):
    """Only explicit French weekly / ordinal-monthly phrases are interpreted."""
    text = normalize_text(text)
    days = "lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
    monthly = re.search(
        rf"\b(?:tous les|les?|chaque) (dernier|premier|deuxieme|troisieme|quatrieme|"
        rf"1er|2eme|3eme|4eme)s? ({days})s? (?:de chaque|du) mois\b", text
    )
    if monthly:
        ranks = {"dernier": -1, "premier": 1, "1er": 1, "deuxieme": 2, "2eme": 2,
                 "troisieme": 3, "3eme": 3, "quatrieme": 4, "4eme": 4}
        return WEEKDAYS[monthly[2]], ranks[monthly[1]]
    weekly = re.search(rf"\b(?:tous les|chaque) ({days})s?\b", text)
    return (WEEKDAYS[weekly[1]], 0) if weekly else None


def _periods(item: dict) -> list[dict]:
    value = item.get("takesPlaceAt") or _find(item, "takesPlaceAt")
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [period for period in value if isinstance(period, dict)]
    return []


def _period_dates(period: dict, reference_date: date, recurrence_text: str = "") -> tuple[date, date] | None:
    start_raw = period.get("startDate") or _find(period, "startDate")
    end_raw = period.get("endDate") or _find(period, "endDate") or start_raw
    if not start_raw or not end_raw:
        return None
    try:
        start_day = date.fromisoformat(str(start_raw)[:10])
        end_day = date.fromisoformat(str(end_raw)[:10])
    except ValueError:
        return None
    if end_day < reference_date:
        return None
    candidate = max(start_day, reference_date)
    rule = _recurrence_rule(recurrence_text) if start_day != end_day else None
    if rule:
        weekday, rank = rule
        while candidate <= end_day:
            if candidate.weekday() == weekday and (
                rank == 0 or (rank == -1 and (candidate + timedelta(days=7)).month != candidate.month)
                or (rank > 0 and (candidate.day - 1) // 7 + 1 == rank)
            ):
                return candidate, candidate
            candidate += timedelta(days=1)
        return None
    raw_days = period.get("appliesOnDay") or _find(period, "appliesOnDay") or []
    if isinstance(raw_days, (dict, str)):
        raw_days = [raw_days]
    weekdays = set()
    for raw_day in raw_days if isinstance(raw_days, list) else []:
        value = raw_day.get("key") if isinstance(raw_day, dict) else raw_day
        value = str(value or _localized(raw_day)).strip().lower().rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        if value in WEEKDAYS:
            weekdays.add(WEEKDAYS[value])
    if weekdays:
        while candidate <= end_day and candidate.weekday() not in weekdays:
            candidate += timedelta(days=1)
        if candidate > end_day:
            return None
        return candidate, candidate
    return start_day, end_day


def _description(item: dict) -> str:
    root = item.get("hasDescription") or []
    text = _localized(_find(root, "shortDescription")) or _localized(_find(root, "description"))
    return _clean_text(text, 700) if text else ""


def _schedule(item: dict, periods: list[dict]) -> str:
    parts: list[str] = []
    day_labels: list[str] = []
    for period in periods:
        raw_days = period.get("appliesOnDay") or []
        if isinstance(raw_days, dict):
            raw_days = [raw_days]
        for raw_day in raw_days if isinstance(raw_days, list) else []:
            label = _localized(raw_day.get("label") if isinstance(raw_day, dict) else raw_day)
            if label and label not in day_labels:
                day_labels.append(label)
    if day_labels:
        parts.append("Jours habituels : " + ", ".join(day_labels))
    for period in periods:
        opens = _localized(period.get("startTime"))
        closes = _localized(period.get("endTime"))
        same_day = period.get("startDate") == period.get("endDate")
        if opens and closes and (same_day or period.get("appliesOnDay")):
            parts.append(f"{opens} à {closes}")
    specs = _find(item.get("isLocatedAt") or [], "openingHoursSpecification") or []
    if isinstance(specs, dict):
        specs = [specs]
    for spec in specs if isinstance(specs, list) else []:
        information = _localized(spec.get("additionalInformation"))
        if information:
            parts.append(information)
            continue
        opens = _localized(spec.get("opens"))
        closes = _localized(spec.get("closes"))
        if opens and closes:
            parts.append(f"{opens} à {closes}")
    return _clean_text(" · ".join(dict.fromkeys(parts)), 700) if parts else ""


def _price(item: dict) -> str:
    offers = item.get("offers") or []
    policy = _localized(_find(offers, "hasEligiblePolicy"))
    if "gratuit" in policy.lower() or "free" in policy.lower():
        return "Gratuit"
    minimum = _localized(_find(offers, "minPrice"))
    maximum = _localized(_find(offers, "maxPrice"))
    currency = _localized(_find(offers, "priceCurrency")) or "EUR"
    suffix = " €" if currency == "EUR" else f" {currency}"
    if minimum and maximum and minimum != maximum:
        return f"De {minimum}{suffix} à {maximum}{suffix}"
    value = minimum or maximum or _localized(_find(offers, "price"))
    return f"{value}{suffix}" if value else ""


def _homepage(item: dict) -> str:
    url = _localized(_find(item.get("hasContact") or [], "homepage"))
    return url if url.startswith(("http://", "https://")) else ""


def _combine(day: Any, clock: Any, *, end: bool = False) -> tuple[datetime | None, bool]:
    if not day:
        return None, False
    day_text = str(day).strip()[:10]
    clock_text = _localized(clock)
    known = bool(clock_text)
    if known:
        parsed = parse_datetime(f"{day_text}T{clock_text}")
    else:
        local_time = time(23, 59, 59) if end else time(0, 0)
        parsed = datetime.combine(datetime.fromisoformat(day_text).date(), local_time, tzinfo=PARIS).astimezone(UTC)
    return parsed, known


def _next_period_occurrence(
    period: dict, reference_date: date, now: datetime, recurrence_text: str,
) -> tuple[datetime, datetime, bool] | None:
    """Advance an explicitly recurring period past its closed occurrence."""
    while effective_dates := _period_dates(period, reference_date, recurrence_text):
        start_day, end_day = effective_dates
        start, start_time_known = _combine(
            start_day.isoformat(), period.get("startTime") or _find(period, "startTime"),
        )
        end, _ = _combine(
            end_day.isoformat(), period.get("endTime") or _find(period, "endTime"), end=True,
        )
        if not start or not end or end < start:
            return None
        if ensure_utc(end) >= now:
            return start, end, start_time_known
        if end_day == date.max:
            return None
        # _period_dates only advances documented recurrences. A fixed event or
        # an expired validity range will return None, never an invented date.
        reference_date = end_day + timedelta(days=1)
    return None


def _parse_item(
    item: dict, requested_type: str, *, reference_date: date | None = None,
    now: datetime | None = None, lookahead_until: datetime | None = None,
) -> list[dict]:
    title = _localized(item.get("label") or item.get("name") or item.get("rdfs:label"))
    external_base = str(item.get("uuid") or item.get("id") or item.get("@id") or item.get("uri") or "").strip()
    source_url = str(item.get("uri") or item.get("@id") or "").strip()
    if not title or not external_base or not source_url.startswith(("http://", "https://")):
        return []
    address_root = item.get("isLocatedAt") or item.get("location") or item
    city = _localized(_find(address_root, "hasAddressCity", "addressCity", "city"))
    postal_code = _localized(_find(address_root, "postalCode"))
    street_parts = _text_values(_find(address_root, "streetAddress"))
    street = ", ".join(street_parts)
    venue = street_parts[0] if len(street_parts) > 1 else ""
    region = _localized(_find(address_root, "hasAddressRegion", "addressRegion", "region"))
    region = region or infer_french_region(postal_code, city)
    latitude = _localized(_find(address_root, "latitude", "lat")) or None
    longitude = _localized(_find(address_root, "longitude", "lon", "lng")) or None
    producer = _localized(item.get("hasBeenCreatedBy") or _find(item, "hasBeenCreatedBy"))
    source_updated_at = parse_datetime(item.get("lastUpdate") or _find(item, "lastUpdate"))
    periods = _periods(item)
    description = _description(item)
    if not _relevant_event(title, description):
        logger.info("DATAtourisme hors sujet ignoré : %s (%s)", title, external_base)
        return []
    schedule_text = _schedule(item, periods)
    price_text = _price(item)
    website_url = _homepage(item)
    # Keep date-only callers deterministic while checking actual closing times
    # during live collection, including changes of UTC offset in Paris.
    now = ensure_utc(now or (
        datetime.combine(reference_date, time.min, tzinfo=PARIS) if reference_date else utcnow()
    ))
    reference_date = reference_date or now.astimezone(PARIS).date()
    lookahead_until = ensure_utc(lookahead_until) if lookahead_until else None
    events = []
    for period in periods:
        occurrence = _next_period_occurrence(
            period, reference_date, now, description + " " + schedule_text,
        )
        while occurrence:
            start, end, start_time_known = occurrence
            external_id = f"{external_base}|{ensure_utc(start).isoformat()}"
            events.append({
                "external_id": external_id, "title": title, "event_type": _event_type(item, requested_type),
                "description": description, "schedule_text": _schedule(item, [period]),
                "price_text": price_text, "website_url": website_url,
                "start_at": start, "end_at": end, "start_time_known": start_time_known,
                "organizer": producer, "venue_name": venue, "address": street, "postal_code": postal_code,
                "city": city, "region": region, "country": "France", "latitude": latitude, "longitude": longitude,
                "producer_name": producer, "source_updated_at": source_updated_at, "source_url": source_url,
            })
            if not lookahead_until or ensure_utc(end) >= lookahead_until:
                break
            # Retain the next documented occurrence before this one expires,
            # so the hourly purge cannot leave a gap between full collections.
            following = ensure_utc(end) + timedelta(seconds=1)
            occurrence = _next_period_occurrence(
                period, following.astimezone(PARIS).date(), following, description + " " + schedule_text,
            )
    return events


def fetch_datatourisme_events(api_key: str) -> list[dict]:
    settings = get_settings()
    results: list[dict] = []
    now = utcnow()
    lookahead_until = now + timedelta(minutes=(
        settings.brocante_ingest_interval_minutes + settings.ingest_interval_minutes + 15
    ))
    headers = {"X-API-Key": api_key, "User-Agent": settings.scraper_user_agent, "Accept": "application/json"}
    with httpx.Client(timeout=settings.scraper_timeout_seconds, follow_redirects=True, headers=headers) as client:
        for requested_type in TYPE_LABELS:
            url = API_URL
            params: dict[str, Any] | None = {
                "type": requested_type, "lang": "fr", "page_size": 250,
                "fields": "uuid,uri,label,type,takesPlaceAt,isLocatedAt,hasBeenCreatedBy,lastUpdate,hasDescription,offers.priceSpecification,hasContact.homepage",
            }
            pages = 0
            expected_total: int | None = None
            received_total = 0
            seen_uuids: set[str] = set()
            while url and pages < settings.max_pages_per_source:
                response = client.get(url, params=params)
                response.raise_for_status()
                payload = response.json()
                meta = payload.get("meta") if isinstance(payload, dict) else None
                total = meta.get("total") if isinstance(meta, dict) else None
                raw_items = next((payload[key] for key in ("objects", "data", "items", "results", "content")
                                  if isinstance(payload, dict) and isinstance(payload.get(key), list)), None)
                if type(total) is not int or total < 0 or raw_items is None or any(
                    not isinstance(item, dict) for item in raw_items
                ):
                    raise RuntimeError("Réponse DATAtourisme invalide : collecte interrompue sans remplacement des fiches.")
                if expected_total is not None and total != expected_total:
                    raise RuntimeError("Le total DATAtourisme a changé pendant la pagination : collecte à relancer.")
                expected_total = total
                received_total += len(raw_items)
                for item in raw_items:
                    uuid = item.get("uuid")
                    if not isinstance(uuid, str) or not uuid.strip() or uuid in seen_uuids:
                        raise RuntimeError("Identifiant DATAtourisme absent ou répété : collecte annulée.")
                    seen_uuids.add(uuid)
                    results.extend(_parse_item(item, requested_type, now=now, lookahead_until=lookahead_until))
                next_url = meta.get("next") or payload.get("next")
                url = urljoin(API_URL, str(next_url)) if next_url else ""
                params = None
                pages += 1
            if url:
                raise RuntimeError("Pagination DATAtourisme incomplète : limite de pages atteinte.")
            if received_total != expected_total:
                raise RuntimeError(
                    f"Flux DATAtourisme incomplet ({requested_type}) : {received_total} fiches reçues "
                    f"sur {expected_total} annoncées. Collecte annulée."
                )
    return results


def _dedup_key(payload: dict) -> str:
    # Same title is not enough: preserve different venues, sessions and producers.
    raw = "|".join([
        *(normalize_text(payload.get(key, "")) for key in ("title", "city", "postal_code", "address", "producer_name")),
        ensure_utc(payload["start_at"]).isoformat(), ensure_utc(payload["end_at"]).isoformat(),
        str(payload.get("start_time_known", False)),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def purge_finished_brocantes(db: Session, now: datetime | None = None) -> int:
    cutoff = ensure_utc(now or utcnow())
    ids = list(db.scalars(select(BrocanteEvent.id).where(func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) < cutoff)))
    if ids:
        db.execute(delete(BrocanteEvent).where(BrocanteEvent.id.in_(ids)))
    return len(ids)


def _validate_snapshot(db: Session, payloads: list[dict], now: datetime) -> None:
    """Refuse an unexplained mass withdrawal, not normal calendar expiry."""
    expected = {
        external_id.split("|", 1)[0]
        for external_id in db.scalars(select(BrocanteListing.external_id).join(BrocanteEvent).where(
            BrocanteListing.source_key == SOURCE_KEY,
            BrocanteListing.is_active.is_(True),
            func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) >= now,
        ))
    }
    received = {
        payload["external_id"].split("|", 1)[0] for payload in payloads
        if ensure_utc(payload["end_at"]) >= now
    }
    missing = expected - received
    if expected and not received:
        raise RuntimeError("Flux DATAtourisme vide : fiches à venir conservées par sécurité.")
    if len(expected) >= 20 and len(missing) * 2 >= len(expected):
        raise RuntimeError(
            f"Flux DATAtourisme suspect : {len(missing)} sur {len(expected)} événements encore "
            "à venir manquent. Mise à jour annulée, fiches conservées par sécurité."
        )


def _store_snapshot(db: Session, payloads: list[dict], now: datetime) -> tuple[int, int]:
    now = ensure_utc(now)
    _validate_snapshot(db, payloads, now)
    seen: set[str] = set()
    canonical_events: dict[str, BrocanteEvent] = {}
    assigned_keys: dict[int, str] = {}
    inserted = updated = 0
    for payload in payloads:
        if ensure_utc(payload["end_at"]) < now:
            continue
        external_id = payload["external_id"]
        if external_id in seen:
            continue
        seen.add(external_id)
        listing = db.scalar(select(BrocanteListing).where(
            BrocanteListing.source_key == SOURCE_KEY, BrocanteListing.external_id == external_id
        ))
        dedup_key = _dedup_key(payload)
        event = canonical_events.get(dedup_key) or db.scalar(select(BrocanteEvent).where(BrocanteEvent.dedup_key == dedup_key))
        if event is not None and assigned_keys.get(event.id, dedup_key) != dedup_key:
            event = None
        if event is None and listing:
            candidate = listing.event
            # Split a formerly shared fiche when the sources now disagree.
            if assigned_keys.get(candidate.id, dedup_key) == dedup_key:
                event = candidate
        if event is not None:
            event.dedup_key = dedup_key
        if event is None:
            event = BrocanteEvent(
                dedup_key=_dedup_key(payload), first_seen_at=now, created_at=now, **{key: value for key, value in payload.items() if key not in {"external_id", "source_url"}}
            )
            event.slug = slugify(event.title)
            event.last_seen_at = event.updated_at = now
            db.add(event)
            db.flush()
            inserted += 1
        else:
            previous_content = content_state(event)
            for key, value in payload.items():
                if key not in {"external_id", "source_url"}:
                    setattr(event, key, value)
            event.slug = slugify(event.title)
            event.last_seen_at = now
            if content_state(event) != previous_content:
                event.updated_at = now
            updated += 1
        canonical_events[dedup_key] = event
        assigned_keys[event.id] = dedup_key
        if listing is None:
            db.add(BrocanteListing(
                event_id=event.id, source_key=SOURCE_KEY, source_name=SOURCE_NAME,
                external_id=external_id, source_url=payload["source_url"], is_active=True,
                first_seen_at=now, last_seen_at=now,
            ))
        else:
            listing.event = event
            listing.source_url = payload["source_url"]
            listing.is_active = True
            listing.last_seen_at = now
    # Enregistrer d'abord les mises à jour. Une même fiche peut avoir plusieurs
    # identifiants DATAtourisme : retirer une référence périmée ne doit ni
    # supprimer la fiche encore vue, ni laisser l'ORM modifier une ligne déjà
    # supprimée par la cascade SQLite.
    db.flush()
    stale_listing_ids = list(db.scalars(select(BrocanteListing.id).where(
        BrocanteListing.source_key == SOURCE_KEY,
        BrocanteListing.external_id.not_in(seen) if seen else True,
    )))
    if stale_listing_ids:
        db.execute(delete(BrocanteListing).where(BrocanteListing.id.in_(stale_listing_ids)))
        db.flush()
    db.execute(delete(BrocanteEvent).where(~BrocanteEvent.listings.any()))
    purge_finished_brocantes(db, now)
    return inserted, updated


def run_brocante_source_if_due(*, force: bool = False) -> dict:
    settings = get_settings()
    if not settings.datatourisme_api_key:
        return {"status": "disabled", "reason": "missing_api_key"}
    now = utcnow()
    with SessionLocal() as db:
        latest = db.scalar(select(SourceRun).where(
            SourceRun.source_key == SOURCE_KEY, SourceRun.status == "success"
        ).order_by(SourceRun.finished_at.desc()).limit(1))
        if not force and latest and latest.finished_at and ensure_utc(latest.finished_at) > now - timedelta(minutes=settings.brocante_ingest_interval_minutes):
            purge_finished_brocantes(db, now)
            db.commit()
            return {"status": "not_due"}
        run = SourceRun(source_key=SOURCE_KEY, source_name=SOURCE_NAME, started_at=now, status="running")
        db.add(run)
        db.commit()
        try:
            payloads = fetch_datatourisme_events(settings.datatourisme_api_key)
            inserted, updated = _store_snapshot(db, payloads, now)
            run.finished_at = utcnow()
            run.status = "success"
            run.fetched_count = len(payloads)
            run.inserted_count = inserted
            run.updated_count = updated
            db.commit()
            return {"status": "success", "fetched": len(payloads), "inserted": inserted, "updated": updated}
        except Exception as exc:
            db.rollback()
            run = db.get(SourceRun, run.id)
            run.finished_at = utcnow()
            run.status = "error"
            run.error_message = str(exc)[:4000]
            db.commit()
            logger.exception("Échec de la collecte DATAtourisme")
            return {"status": "error", "error": str(exc)}

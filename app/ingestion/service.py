from __future__ import annotations

import json
import hashlib
import logging
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

import fcntl

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.auction_times import day_end
from app.auction_titles import descriptive_auction_title
from app.database import SessionLocal
from app.geography import auction_place, resolve_place
from app.ingestion.connectors import run_connector
from app.ingestion.types import AuctionPayload
from app.publication import content_state
from app.models import (
    Auction, AuctionListing, AuctionSubmission, CorrectionRequest, ObservatoryMonthlySnapshot,
    PrivacyRequest, SourceRun, SourceValidationIssue,
)
from app.ingestion.validation import PayloadValidationIssue, validate_payload_source_date
from app.utils import (
    clean_city, ensure_utc, infer_french_coordinates, infer_french_region,
    make_dedup_key, make_hash, slugify, to_paris, utcnow,
)

logger = logging.getLogger(__name__)


class IngestionBusyError(RuntimeError):
    """Une autre collecte détient déjà le verrou partagé du VPS."""


@contextmanager
def ingestion_lock() -> Iterator[None]:
    lock_path = get_settings().ingest_lock_path
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise IngestionBusyError("Une collecte est déjà en cours") from exc
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"pid={os.getpid()} started_at={utcnow().isoformat()}\n")
            handle.flush()
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


_ENV_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")
_SOURCE_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,119}$")


def _expand_enabled_source_env(value: object) -> object:
    if isinstance(value, dict):
        return {key: _expand_enabled_source_env(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_enabled_source_env(item) for item in value]
    if not isinstance(value, str):
        return value

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in os.environ:
            raise ValueError(f"Variable d'environnement manquante pour une source active: {name}")
        return os.environ[name]

    return _ENV_PATTERN.sub(replace, value)


def load_sources(path: Path | None = None) -> list[dict]:
    source_path = path or get_settings().source_config_path
    if not source_path.exists():
        raise FileNotFoundError(f"Configuration des sources introuvable: {source_path}")
    data = json.loads(source_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("sources.json doit contenir une liste JSON.")

    sources: list[dict] = []
    seen_keys: set[str] = set()
    for index, source in enumerate(data, start=1):
        if not isinstance(source, dict):
            raise ValueError(f"La source n°{index} doit être un objet JSON.")
        key = str(source.get("key", "")).strip()
        if not _SOURCE_KEY_PATTERN.fullmatch(key):
            raise ValueError(f"Identifiant de source invalide à l'entrée n°{index}: {key!r}")
        if key in seen_keys:
            raise ValueError(f"Identifiant de source dupliqué: {key}")
        if not str(source.get("name", "")).strip() or not str(source.get("connector", "")).strip():
            raise ValueError(f"La source {key} exige 'name' et 'connector'.")
        commercial_status = str(source.get("commercial_use_status", "unknown")).strip().lower()
        if commercial_status not in {"allowed", "unknown", "prohibited"}:
            raise ValueError(f"Statut d'usage commercial invalide pour la source {key}: {commercial_status!r}")
        source = {**source, "commercial_use_status": commercial_status}
        seen_keys.add(key)
        expanded = _expand_enabled_source_env(source) if source.get("enabled", False) else source
        sources.append(expanded)
    return sources


def _effective_end(start_at: datetime, end_at: datetime | None, *, time_known=True, end_estimated=False, role="date", end_time_known=True) -> datetime:
    if role == "closing":
        return start_at if time_known else day_end(start_at)
    if not time_known and (end_at is None or end_estimated):
        return day_end(start_at)
    if end_at is not None:
        return end_at if end_time_known or end_estimated else day_end(end_at)
    return start_at + timedelta(hours=get_settings().default_event_duration_hours)


def _status_for(payload: AuctionPayload, now: datetime) -> str:
    end_at = _effective_end(payload.start_at, payload.end_at, time_known=payload.start_time_known,
                           end_estimated=payload.end_is_estimated, role=payload.date_role,
                           end_time_known=payload.end_time_known)
    if end_at < now:
        return "finished"
    if payload.start_at <= now <= end_at:
        return "live"
    return "upcoming"


def _merge_text(current: str, incoming: str) -> str:
    return incoming if incoming and (not current or len(incoming) > len(current)) else current


def upsert_payload(db: Session, payload: AuctionPayload, seen_at: datetime) -> tuple[str, Auction]:
    payload.city, payload.postal_code = auction_place(payload.city, payload.postal_code)
    if not payload.city:
        payload.latitude = payload.longitude = None
    category = (payload.category or "Divers").strip()
    base_title = "Vente aux enchères" if category.lower() in {"divers", "vente publique", "ventes publiques"} else f"Vente — {category}"
    neutral_title = payload.display_title.strip() or (
        f"{base_title} — {payload.city.strip()}" if payload.city.strip() else base_title
    )
    inferred_region = payload.region.strip() or infer_french_region(payload.postal_code, payload.city)
    inferred_latitude, inferred_longitude = infer_french_coordinates(payload.city)
    if not inferred_region or not inferred_latitude or not inferred_longitude:
        place = resolve_place(payload.city, payload.postal_code)
        if place and not (inferred_latitude and inferred_longitude):
            inferred_latitude, inferred_longitude = str(place["lat"]), str(place["lon"])
        if place and not inferred_region and place["postal"]:
            inferred_region = infer_french_region(place["postal"][0], payload.city)
    latitude = payload.latitude or inferred_latitude
    longitude = payload.longitude or inferred_longitude
    dedup_house = payload.house_name
    if payload.dedup_hint:
        dedup_house = f"{dedup_house}|{payload.dedup_hint}"
    dedup_key = make_dedup_key(neutral_title, payload.start_at, payload.city, dedup_house)
    # Le rapprochement garde sa clé historique ; seul le titre public est enrichi.
    public_title = descriptive_auction_title(payload.title, category, payload.city, neutral_title)
    auction = db.scalar(select(Auction).where(Auction.dedup_key == dedup_key))
    if auction is None:
        # Une normalisation du lieu ne doit pas changer l'identifiant de la fiche.
        auction = db.scalar(select(Auction).join(AuctionListing).where(
            AuctionListing.source_key == payload.source_key,
            AuctionListing.source_url == payload.source_url,
            Auction.start_at == payload.start_at,
            or_(Auction.city == "", Auction.city == payload.city),
        ))
        if auction is not None:
            auction.dedup_key = dedup_key
    action = "updated"
    previous_content = content_state(auction) if auction is not None else None
    if auction is None:
        auction = Auction(
            dedup_key=dedup_key,
            title=public_title,
            slug=slugify(public_title),
            summary="",
            auction_type=payload.auction_type,
            category=payload.category or "Divers",
            status=_status_for(payload, seen_at),
            start_at=payload.start_at,
            end_at=payload.end_at,
            house_name=payload.house_name,
            venue_name=payload.venue_name,
            address=payload.address,
            postal_code=payload.postal_code,
            city=payload.city,
            region=inferred_region,
            country=payload.country or "France",
            latitude=latitude,
            longitude=longitude,
            image_url="",
            lots_count=None,
            is_demo=payload.is_demo,
            first_seen_at=seen_at,
            last_seen_at=seen_at,
            created_at=seen_at,
            updated_at=seen_at,
        )
        db.add(auction)
        db.flush()
        action = "inserted"
    else:
        auction.title = public_title
        auction.slug = slugify(auction.title)
        auction.summary = ""
        auction.house_name = _merge_text(auction.house_name, payload.house_name)
        auction.venue_name = _merge_text(auction.venue_name, payload.venue_name)
        auction.address = _merge_text(auction.address, payload.address)
        auction.city = _merge_text(auction.city, payload.city)
        auction.region = _merge_text(auction.region, inferred_region)
        auction.postal_code = _merge_text(auction.postal_code, payload.postal_code)
        if payload.latitude and payload.longitude:
            auction.latitude = payload.latitude
            auction.longitude = payload.longitude
        else:
            auction.latitude = auction.latitude or latitude
            auction.longitude = auction.longitude or longitude
        auction.image_url = ""
        auction.category = payload.category or auction.category
        auction.auction_type = payload.auction_type or auction.auction_type
        auction.end_at = payload.end_at
        auction.lots_count = None
        auction.status = _status_for(payload, seen_at)
        auction.is_demo = auction.is_demo and payload.is_demo
        auction.last_seen_at = seen_at

    auction.start_time_known = payload.start_time_known
    auction.end_time_known = payload.end_time_known
    auction.end_is_estimated = payload.end_is_estimated
    auction.date_role = payload.date_role
    if previous_content is not None and content_state(auction) != previous_content:
        auction.updated_at = seen_at

    listing = db.scalar(select(AuctionListing).where(
        AuctionListing.source_key == payload.source_key,
        AuctionListing.source_url == payload.source_url,
    ))
    if listing is None:
        listing = AuctionListing(
            auction_id=auction.id,
            source_key=payload.source_key,
            source_name=payload.source_name,
            external_id=payload.external_id,
            source_url=payload.source_url,
            catalog_url=payload.catalog_url,
            raw_hash=make_hash(payload),
            is_active=True,
            first_seen_at=seen_at,
            last_seen_at=seen_at,
        )
        db.add(listing)
    else:
        listing.auction_id = auction.id
        listing.external_id = payload.external_id or listing.external_id
        listing.catalog_url = payload.catalog_url or listing.catalog_url
        listing.raw_hash = make_hash(payload)
        listing.is_active = True
        listing.last_seen_at = seen_at
    return action, auction


def _issue_fingerprint(payload: AuctionPayload, issue: PayloadValidationIssue) -> str:
    raw = "|".join((
        payload.source_key,
        payload.external_id,
        payload.source_url,
        ensure_utc(payload.start_at).date().isoformat(),
        issue.code,
    ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _record_validation_issue(
    db: Session, payload: AuctionPayload, issue: PayloadValidationIssue, seen_at: datetime
) -> str:
    fingerprint = _issue_fingerprint(payload, issue)
    saved = db.get(SourceValidationIssue, fingerprint)
    if saved is None:
        saved = SourceValidationIssue(
            fingerprint=fingerprint,
            source_key=payload.source_key,
            source_name=payload.source_name,
            external_id=payload.external_id,
            source_url=payload.source_url,
            auction_start_at=payload.start_at,
            url_date=issue.url_date,
            code=issue.code,
            severity=issue.severity,
            message=issue.message,
            is_active=True,
            first_seen_at=seen_at,
            last_seen_at=seen_at,
        )
        db.add(saved)
    else:
        saved.message = issue.message
        saved.severity = issue.severity
        saved.is_active = True
        saved.last_seen_at = seen_at
        saved.resolved_at = None
    listing = db.scalar(select(AuctionListing).where(
        AuctionListing.source_key == payload.source_key,
        AuctionListing.source_url == payload.source_url,
    ))
    if listing is not None:
        listing.is_active = False
    return fingerprint


def _resolve_missing_validation_issues(
    db: Session, source_key: str, active_fingerprints: set[str], seen_at: datetime
) -> None:
    db.flush()
    issues = db.scalars(select(SourceValidationIssue).where(
        SourceValidationIssue.source_key == source_key,
        SourceValidationIssue.is_active.is_(True),
    )).all()
    for issue in issues:
        if issue.fingerprint not in active_fingerprints:
            issue.is_active = False
            issue.resolved_at = seen_at


def run_source(source: dict, db: Session | None = None) -> dict:
    own_session = db is None
    session = db or SessionLocal()
    started = utcnow()
    run = SourceRun(
        source_key=source.get("key", "unknown"),
        source_name=source.get("name", source.get("key", "Source inconnue")),
        started_at=started,
        status="running",
    )
    session.add(run)
    session.commit()
    try:
        payloads = run_connector(source)
        if source.get("complete_snapshot") and not payloads and not source.get("allow_empty_snapshot", False):
            raise ValueError("Snapshot vide: désactivation des anciennes annonces annulée par sécurité.")
        inserted = updated = rejected = 0
        active_issue_fingerprints: set[str] = set()
        for payload in payloads:
            issue = validate_payload_source_date(payload, source)
            if issue is not None:
                fingerprint = _record_validation_issue(session, payload, issue, started)
                active_issue_fingerprints.add(fingerprint)
                rejected += 1
                logger.warning(
                    "Fiche bloquée pour %s (%s): %s — %s",
                    payload.source_key, payload.external_id or "sans identifiant",
                    issue.message, payload.source_url,
                )
                continue
            action, _auction = upsert_payload(session, payload, started)
            inserted += action == "inserted"
            updated += action == "updated"
        _resolve_missing_validation_issues(session, source["key"], active_issue_fingerprints, started)
        if source.get("complete_snapshot"):
            # SessionLocal utilise autoflush=False : enregistrer les nouveaux
            # last_seen_at avant de chercher les fiches réellement absentes.
            session.flush()
            stale = session.scalars(select(AuctionListing).where(
                AuctionListing.source_key == source["key"],
                AuctionListing.last_seen_at < started,
            )).all()
            for listing in stale:
                listing.is_active = False
        run.status = "success"
        run.fetched_count = len(payloads)
        run.inserted_count = inserted
        run.updated_count = updated
        run.finished_at = utcnow()
        session.commit()
        return {
            "source": source["key"], "status": "success", "fetched": len(payloads),
            "inserted": inserted, "updated": updated, "rejected": rejected,
        }
    except Exception as exc:
        logger.exception("Échec de la source %s", source.get("key"))
        session.rollback()
        saved_run = session.get(SourceRun, run.id)
        if saved_run:
            saved_run.status = "error"
            saved_run.error_message = str(exc)[:4000]
            saved_run.finished_at = utcnow()
            session.commit()
        return {"source": source.get("key"), "status": "error", "error": str(exc)}
    finally:
        if own_session:
            session.close()


def refresh_auction_statuses(db: Session | None = None) -> None:
    own_session = db is None
    session = db or SessionLocal()
    now = utcnow()
    for auction in session.scalars(select(Auction)).all():
        start_at = ensure_utc(auction.start_at)
        end_at = ensure_utc(auction.end_at) if auction.end_at else None
        effective_end = _effective_end(start_at, end_at, time_known=auction.start_time_known,
                                       end_estimated=auction.end_is_estimated, role=auction.date_role,
                                       end_time_known=auction.end_time_known)
        if effective_end < now:
            status = "finished"
        elif start_at <= now <= effective_end:
            status = "live"
        else:
            status = "upcoming"
        if auction.status != status:
            auction.status = status
            auction.updated_at = now
    session.commit()
    if own_session:
        session.close()


def delete_finished_auctions(db: Session | None = None) -> int:
    """Supprime les ventes terminées ou qui n'ont plus aucune source active."""
    own_session = db is None
    session = db or SessionLocal()
    obsolete = session.scalars(select(Auction).where(or_(
        Auction.status == "finished",
        ~Auction.listings.any(AuctionListing.is_active.is_(True)),
    ))).all()
    for auction in obsolete:
        session.delete(auction)
    session.commit()
    if own_session:
        session.close()
    return len(obsolete)


def clean_unknown_cities() -> int:
    """Nettoie les anciens lieux manquants, sans supprimer les fiches."""
    with SessionLocal() as db:
        corrected = 0
        for auction in db.scalars(select(Auction).where(Auction.city != "")):
            city, postal = auction_place(auction.city, auction.postal_code)
            if (city, postal) == (auction.city, auction.postal_code):
                continue
            suffix = " — " + auction.city
            if auction.title.endswith(suffix):
                auction.title = auction.title.removesuffix(suffix) + (" — " + city if city else "")
            auction.city, auction.postal_code = city, postal
            place = resolve_place(city, postal)
            if place:
                auction.latitude, auction.longitude = str(place["lat"]), str(place["lon"])
                auction.region = auction.region or infer_french_region(postal, city)
            elif not city:
                auction.latitude = auction.longitude = None
            auction.updated_at = utcnow()
            corrected += 1
        db.commit()
    return corrected


def update_monthly_observatory_snapshot(db: Session | None = None) -> ObservatoryMonthlySnapshot:
    """Mémorise seulement des compteurs agrégés, jamais les ventes terminées."""
    own_session = db is None
    session = db or SessionLocal()
    now = utcnow()
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    total = int(session.scalar(select(func.count(Auction.id)).where(active, active_listing)) or 0)
    modes = session.execute(
        select(Auction.auction_type, func.count(Auction.id)).where(active, active_listing)
        .group_by(Auction.auction_type).order_by(func.count(Auction.id).desc())
    ).all()
    categories = session.execute(
        select(Auction.category, func.count(Auction.id)).where(active, active_listing, Auction.category != "")
        .group_by(Auction.category).order_by(func.count(Auction.id).desc()).limit(10)
    ).all()
    regions = session.execute(
        select(Auction.region, func.count(Auction.id)).where(active, active_listing, Auction.region != "")
        .group_by(Auction.region).order_by(func.count(Auction.id).desc()).limit(10)
    ).all()
    city_count = len({clean_city(city).casefold() for city in session.scalars(
        select(Auction.city).where(active, active_listing)
    ) if clean_city(city)})

    region_count = int(session.scalar(
        select(func.count(func.distinct(func.lower(Auction.region)))).where(active, active_listing, Auction.region != "")
    ) or 0)
    source_count = int(session.scalar(
        select(func.count(func.distinct(AuctionListing.source_key))).join(Auction).where(
            AuctionListing.is_active.is_(True), active
        )
    ) or 0)
    month = to_paris(now).strftime("%Y-%m")
    snapshot = session.get(ObservatoryMonthlySnapshot, month)
    if snapshot is None:
        snapshot = ObservatoryMonthlySnapshot(month=month, captured_at=now)
        session.add(snapshot)
    snapshot.captured_at = now
    snapshot.total = total
    snapshot.city_count = city_count
    snapshot.region_count = region_count
    snapshot.source_count = source_count
    snapshot.modes_json = json.dumps([[name, count] for name, count in modes], ensure_ascii=False)
    snapshot.categories_json = json.dumps([[name, count] for name, count in categories], ensure_ascii=False)
    snapshot.regions_json = json.dumps([[name, count] for name, count in regions], ensure_ascii=False)
    session.commit()
    if own_session:
        session.close()
    return snapshot


def delete_expired_personal_requests(db: Session | None = None) -> dict[str, int]:
    """Supprime les données de formulaire arrivées à leur durée maximale."""
    own_session = db is None
    session = db or SessionLocal()
    now = utcnow()
    models_and_days = ((AuctionSubmission, 365), (CorrectionRequest, 365), (PrivacyRequest, 1095))
    deleted: dict[str, int] = {}
    for model, days in models_and_days:
        items = session.scalars(select(model).where(model.created_at < now - timedelta(days=days))).all()
        deleted[model.__tablename__] = len(items)
        for item in items:
            session.delete(item)
    session.commit()
    if own_session:
        session.close()
    return deleted


def deactivate_disabled_source_listings(sources: list[dict], db: Session | None = None) -> int:
    """Retire de l'affichage les fiches d'une source volontairement désactivée."""
    own_session = db is None
    session = db or SessionLocal()
    disabled_keys = {source["key"] for source in sources if not source.get("enabled", False)}
    changed = 0
    if disabled_keys:
        listings = session.scalars(select(AuctionListing).where(
            AuctionListing.source_key.in_(disabled_keys),
            AuctionListing.is_active.is_(True),
        )).all()
        for listing in listings:
            listing.is_active = False
            changed += 1
        session.commit()
    if own_session:
        session.close()
    return changed


def run_all_sources(source_key: str | None = None) -> list[dict]:
    with ingestion_lock():
        results: list[dict] = []
        sources = load_sources()
        if source_key is None:
            deactivate_disabled_source_listings(sources)
        for source in sources:
            if not source.get("enabled", False):
                continue
            if source_key and source.get("key") != source_key:
                continue
            results.append(run_source(source))
        refresh_auction_statuses()
        deleted = delete_finished_auctions()
        if deleted:
            logger.info("Ventes terminées supprimées: %s", deleted)
        personal_deleted = delete_expired_personal_requests()
        if any(personal_deleted.values()):
            logger.info("Données personnelles expirées supprimées: %s", personal_deleted)
        update_monthly_observatory_snapshot()
        return results


def seed_demo_if_needed() -> None:
    if not get_settings().seed_demo:
        return
    with SessionLocal() as db:
        if db.query(Auction).count() > 0:
            return
    for source in load_sources():
        if source.get("connector") == "demo" and source.get("enabled", False):
            run_source(source)
            break

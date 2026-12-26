from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import timedelta
from email.utils import format_datetime as format_rfc2822
from math import ceil
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from xml.sax.saxutils import escape as xml_escape

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.database import get_db, init_db
from app.email_alerts import email_alerts_configured, new_token, send_confirmation_email, token_hash
from app.guides import GUIDES, GUIDE_FAQS
from app.geography import communes, distance_km, nearby_ids, nearby_distances, resolve_place, resolve_search_place, search_places
from app.discovery import brocante_calendar_content, itinerary_url, quick_date_bounds, quick_search_links
from app.auction_times import display_date, structured_date, date_label
from app.brocante_presentation import brocante_dates
from app.event_metadata import brocante_description, organizer_metadata, brocante_search_metadata, auction_search_metadata
from app.brocante_local import departments, local_catalog, published_places
from app.ingestion.service import (
    IngestionBusyError, load_sources, run_all_sources, seed_demo_if_needed,
    clean_unknown_cities, update_monthly_observatory_snapshot, upsert_payload,
)
from app.ingestion.types import AuctionPayload
from app.models import (
    Auction, AuctionListing, AuctionSubmission, BrocanteEvent, BrocanteListing, CorrectionRequest, EmailAlertSubscription, ObservatoryMonthlySnapshot,
    PrivacyRequest, SourceRun,
    SourceValidationIssue,
)
from app.seo_content import (
    CATEGORY_DESCRIPTIONS, PERMANENT_AUCTION_CITIES, REGION_DESCRIPTIONS,
    category_description, region_description,
)
from app.utils import FRENCH_DEPARTMENTS_BY_REGION, clean_city, ensure_utc, format_fr_datetime, parse_datetime, slugify, to_paris, utcnow

settings = get_settings()
BASE_DIR = Path(__file__).resolve().parent
STYLESHEET_VERSION = "20261221-local"
mimetypes.add_type("image/webp", ".webp")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_demo_if_needed()
    clean_unknown_cities()
    update_monthly_observatory_snapshot()
    yield


app = FastAPI(
    title=settings.site_name,
    description=settings.site_description,
    docs_url="/docs" if settings.debug else None,
    redoc_url=None,
    lifespan=lifespan,
)
site_host = urlparse(settings.base_url).hostname
trusted_hosts = {"127.0.0.1", "localhost", "testserver"}
if site_host:
    trusted_hosts.add(site_host)
    trusted_hosts.add(site_host.removeprefix("www."))
    trusted_hosts.add(f"www.{site_host.removeprefix('www.')}")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(trusted_hosts))
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.filters["datetime_fr"] = format_fr_datetime
templates.env.filters["sale_date"] = display_date
templates.env.globals["date_label"] = date_label
templates.env.globals["brocante_dates"] = brocante_dates
templates.env.filters["slugify"] = slugify
templates.env.filters["clean_city"] = clean_city

MODE_LABELS = {"online": "En ligne", "physical": "En salle", "hybrid": "Hybride"}
STATUS_LABELS = {"upcoming": "À venir", "live": "En cours", "finished": "Terminée"}
MONTH_LABELS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]
templates.env.globals.update(mode_labels=MODE_LABELS, status_labels=STATUS_LABELS)
BROCANTE_TYPE_LABELS = {"braderie": "Braderie", "brocante": "Brocante", "vide-grenier": "Vide-grenier"}
templates.env.globals["brocante_type_labels"] = BROCANTE_TYPE_LABELS


@app.get("/google35947779e611caa8.html", include_in_schema=False)
def google_site_verification():
    return FileResponse(
        BASE_DIR / "static" / "google35947779e611caa8.html",
        media_type="text/html",
    )

FORM_TOKEN_MAX_AGE_SECONDS = 12 * 60 * 60
FORM_RATE_LIMIT_PER_HOUR = 5
ADMIN_AUTH_MAX_FAILURES = 10
ADMIN_AUTH_WINDOW_SECONDS = 15 * 60
_admin_auth_failures: dict[str, list[float]] = {}


def _admin_token_is_configured() -> bool:
    return (
        settings.admin_token not in {"", "change-me", "remplacez-par-un-secret-long-et-aleatoire"}
        and len(settings.admin_token) >= 24
    )


def _make_form_token(form_name: str, issued_at: int | None = None) -> str:
    timestamp = issued_at if issued_at is not None else int(utcnow().timestamp())
    payload = f"{form_name}:{timestamp}"
    signature = hmac.new(
        settings.admin_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"{timestamp}.{signature}"


def _valid_form_token(token: str, form_name: str) -> bool:
    try:
        timestamp_text, signature = token.split(".", 1)
        timestamp = int(timestamp_text)
    except (ValueError, AttributeError):
        return False
    age = int(utcnow().timestamp()) - timestamp
    if age < 0 or age > FORM_TOKEN_MAX_AGE_SECONDS:
        return False
    expected = _make_form_token(form_name, timestamp).split(".", 1)[1]
    return hmac.compare_digest(signature, expected)


def _email_rate_limited(db: Session, model, email: str) -> bool:
    if not email:
        return False
    cutoff = utcnow() - timedelta(hours=1)
    count = db.scalar(
        select(func.count(model.id)).where(
            func.lower(model.contact_email) == email.lower(),
            model.created_at >= cutoff,
        )
    )
    return int(count or 0) >= FORM_RATE_LIMIT_PER_HOUR


def _listing_path(path: str) -> bool:
    return path in {"/", "/brocantes"} or bool(re.fullmatch(
        r"/(?:ville|region|categorie|brocantes/(?:region|departement))/[^/]+", path
    ))


def _page_url(request: Request, page: int) -> str:
    params = [(key, value) for key, value in request.query_params.multi_items() if key != "page"]
    if page > 1:
        params.append(("page", str(page)))
    query = urlencode(params)
    return request.url.path + (f"?{query}" if query else "")


def _pagination_context(request: Request, page: int) -> dict:
    filtered = any(key != "page" for key in request.query_params)
    path = request.url.path
    if page > 1 and not filtered:
        path = _page_url(request, page)
    return {
        "canonical": settings.base_url + path,
        "noindex": filtered,
        "page_url": lambda number: _page_url(request, number),
    }


@app.middleware("http")
async def security_headers(request: Request, call_next):
    csp_nonce = secrets.token_urlsafe(18)
    request.state.csp_nonce = csp_nonce
    request_path = request.scope.get("path", "")
    admin_client = ""
    if (request.method == "GET" and _listing_path(request_path)
            and request.query_params.getlist("page") == ["1"]):
        response = RedirectResponse(_page_url(request, 1), status_code=301)
    elif request_path.startswith("/api/admin/"):
        admin_client = (
            request.headers.get("cf-connecting-ip")
            or (request.client.host if request.client else "unknown")
        )
        now = time.monotonic()
        recent = [
            attempt for attempt in _admin_auth_failures.get(admin_client, [])
            if now - attempt < ADMIN_AUTH_WINDOW_SECONDS
        ]
        _admin_auth_failures[admin_client] = recent
        if len(recent) >= ADMIN_AUTH_MAX_FAILURES:
            response = JSONResponse(
                {"detail": "Trop de tentatives. Réessayez dans quelques minutes."},
                status_code=429,
                headers={"Retry-After": str(ADMIN_AUTH_WINDOW_SECONDS)},
            )
        else:
            response = await call_next(request)
            if response.status_code == 401:
                recent.append(now)
            elif response.status_code < 400:
                _admin_auth_failures.pop(admin_client, None)
    else:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self)")
    script_sources = ["'self'", f"'nonce-{csp_nonce}'", "'strict-dynamic'"]
    if settings.ads_enabled:
        script_sources.extend(["'unsafe-inline'", "'unsafe-eval'", "https:", "http:"])
    response.headers.setdefault("Content-Security-Policy", "; ".join([
        "default-src 'self'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-ancestors 'self'",
        "form-action 'self'",
        f"script-src {' '.join(script_sources)}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https:",
        "font-src 'self' data: https:",
        "connect-src 'self' https:",
        "frame-src 'self' https:",
        "worker-src 'self' blob:",
        "upgrade-insecure-requests",
    ]))
    stylesheet_url = getattr(request.state, "stylesheet_url", None)
    if (
        stylesheet_url
        and request.method == "GET"
        and response.status_code == 200
        and response.headers.get("Content-Type", "").startswith("text/html")
    ):
        # Start the render-blocking CSS fetch before the HTML body has arrived.
        response.headers.append("Link", f"<{stylesheet_url}>; rel=preload; as=style")
    if request_path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=604800, immutable")
    if request_path in {"/rss.xml", "/brocantes/rss.xml"}:
        # Feeds remain usable by subscribers; they are not search-result pages.
        response.headers["X-Robots-Tag"] = "noindex"
    if request_path == "/administration" or request_path.startswith("/api/admin/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _base_context(request: Request, **extra) -> dict:
    stylesheet_url = f"{request.url_for('static', path='/css/app.css')}?v={STYLESHEET_VERSION}"
    request.state.stylesheet_url = stylesheet_url
    context = {
        "request": request,
        "settings": settings,
        "site_name": settings.site_name,
        "base_url": settings.base_url,
        "current_year": utcnow().year,
        "ads_enabled": (
            settings.ads_enabled
            and settings.adsense_client.startswith("ca-pub-")
            and settings.adsense_client != "ca-pub-0000000000000000"
            and bool(settings.cmp_script_url)
        ),
        "allow_remote_images": settings.allow_remote_images,
        "csp_nonce": getattr(request.state, "csp_nonce", ""),
        "stylesheet_url": stylesheet_url,
        "noindex": False,
    }
    context.update(extra)
    return context


def _conditions(
    q: str = "",
    auction_type: str = "",
    category: str = "",
    region: str = "",
    date_range: str = "",
    status: str = "active",
    city: str | list[str] = "",
    date_on: str = "",
    horizon: str = "",
    *, near: str = "", radius: str = "50", db: Session | None = None,
) -> list:
    now = utcnow()
    conditions: list = []
    if status not in {"finished", "all"}:
        conditions.append(Auction.listings.any(AuctionListing.is_active.is_(True)))
    if status == "finished":
        conditions.append(Auction.status == "finished")
    elif status == "all":
        pass
    else:
        conditions.append(Auction.status.in_(["upcoming", "live"]))
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(or_(
            Auction.title.ilike(pattern), Auction.summary.ilike(pattern), Auction.city.ilike(pattern),
            Auction.house_name.ilike(pattern), Auction.category.ilike(pattern),
        ))
    if auction_type in MODE_LABELS:
        conditions.append(Auction.auction_type == auction_type)
    if category:
        conditions.append(Auction.category == category)
    if region:
        conditions.append(Auction.region == region)
    if near:
        city = ""
    if isinstance(city, list):
        if city:
            conditions.append(Auction.city.in_(city))
    elif city:
        conditions.append(Auction.city == city)
    if near:
        if radius not in {"25", "50", "100"}:
            raise HTTPException(400, "Choisissez un rayon de 25, 50 ou 100 km.")
        place = resolve_search_place(near)
        ids = nearby_ids(db, place, int(radius)) if place and db is not None else []
        conditions.append(Auction.id.in_(ids))
    if date_range in {"1", "7", "30", "90"}:
        conditions.append(Auction.start_at <= now + timedelta(days=int(date_range)))
        conditions.append(Auction.start_at >= now - timedelta(hours=6))
    if bounds := quick_date_bounds(date_range, now):
        conditions.extend((Auction.start_at < bounds[1], func.coalesce(Auction.end_at, Auction.start_at) >= bounds[0]))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_on):
        day_start = parse_datetime(f"{date_on}T00:00:00")
        if day_start is not None:
            conditions.append(Auction.start_at >= day_start)
            conditions.append(Auction.start_at < day_start + timedelta(days=1))
    if horizon == "8-14":
        conditions.extend((Auction.start_at > now + timedelta(days=7), Auction.start_at <= now + timedelta(days=14)))
    elif horizon == "15-30":
        conditions.extend((Auction.start_at > now + timedelta(days=14), Auction.start_at <= now + timedelta(days=30)))
    elif horizon == "30-plus":
        conditions.append(Auction.start_at > now + timedelta(days=30))
    return conditions


def _repeated_titles(db: Session) -> set[str]:
    # Même intitulé sur toutes les pages, quelle que soit la pagination.
    return set(db.scalars(
        select(Auction.title).where(*_conditions()).group_by(Auction.title)
        .having(func.count(Auction.id) > 1)
    ))


def _listing_context(
    request: Request,
    db: Session,
    *,
    q: str = "",
    auction_type: str = "",
    category: str = "",
    region: str = "",
    city: str | list[str] = "",
    date_range: str = "",
    date_on: str = "",
    horizon: str = "",
    status: str = "active",
    page: int = 1,
    page_title: str | None = None,
    page_intro: str | None = None,
    meta_description: str | None = None,
    seo_landing: dict | None = None,
    near: str = "",
    radius: str = "50",
) -> dict:
    sort = request.query_params.get("sort", "date")
    if sort not in {"date", "newest", "distance"}:
        sort = "date"
    sort_place = resolve_search_place(near) if near else None
    if sort == "distance" and not sort_place:
        sort = "date"
    distances = nearby_distances(db, sort_place, int(radius) if radius in {"25", "50", "100"} else 50) if sort_place else {}
    conditions = _conditions(q, auction_type, category, region, date_range, status, city, date_on, horizon,
                             near=near, radius=radius, db=db)
    count_stmt = select(
        func.count(Auction.id),
        *(func.sum(case((Auction.auction_type == mode, 1), else_=0)) for mode in MODE_LABELS),
    )
    if conditions:
        count_stmt = count_stmt.where(*conditions)
    count_row = db.execute(count_stmt).one()
    total = int(count_row[0] or 0)
    selection_counts = {mode: int(value or 0) for mode, value in zip(MODE_LABELS, count_row[1:])}
    pages = max(1, ceil(total / settings.items_per_page))
    if not 1 <= page <= pages:
        raise HTTPException(404)
    stmt = select(Auction).options(selectinload(Auction.listings))
    if conditions:
        stmt = stmt.where(*conditions)
    if sort == "newest":
        stmt = stmt.order_by(Auction.first_seen_at.desc(), Auction.id.desc())
    elif sort == "distance" and distances:
        stmt = stmt.order_by(case(distances, value=Auction.id, else_=100000), Auction.start_at.asc(), Auction.id.asc())
    elif status == "finished":
        stmt = stmt.order_by(Auction.start_at.desc())
    else:
        stmt = stmt.order_by(Auction.start_at.asc(), Auction.id.asc())
    auctions = db.scalars(
        stmt.offset((page - 1) * settings.items_per_page).limit(settings.items_per_page)
    ).unique().all()

    active_condition = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    categories = db.execute(
        select(Auction.category, func.count(Auction.id))
        .where(active_condition, active_listing)
        .group_by(Auction.category)
        .order_by(func.count(Auction.id).desc(), Auction.category.asc())
    ).all()
    regions = db.execute(
        select(Auction.region, func.count(Auction.id))
        .where(active_condition, active_listing, Auction.region != "")
        .group_by(Auction.region)
        .order_by(func.count(Auction.id).desc(), Auction.region.asc())
    ).all()
    filter_categories = sorted(categories, key=lambda item: slugify(item[0]))
    filter_regions = sorted(regions, key=lambda item: slugify(item[0]))
    stats = {
        "active": int(db.scalar(select(func.count(Auction.id)).where(active_condition, active_listing)) or 0),
        "sources": int(db.scalar(select(func.count(func.distinct(AuctionListing.source_key))).where(AuctionListing.is_active.is_(True))) or 0),
    }
    last_update_at = db.scalar(
        select(SourceRun.finished_at)
        .where(SourceRun.status == "success", SourceRun.finished_at.is_not(None))
        .order_by(SourceRun.finished_at.desc())
        .limit(1)
    )

    map_stmt = select(
        Auction.id, Auction.slug, Auction.title, Auction.city,
        Auction.latitude, Auction.longitude, Auction.auction_type,
    ).where(*conditions, Auction.latitude.is_not(None), Auction.longitude.is_not(None)).limit(500)
    map_points: list[dict] = []
    for row in db.execute(map_stmt):
        if not clean_city(row.city):
            continue
        try:
            latitude = float(row.latitude)
            longitude = float(row.longitude)
        except (TypeError, ValueError):
            continue
        map_points.append({
            "id": row.id, "slug": row.slug, "title": row.title, "city": row.city,
            "latitude": latitude, "longitude": longitude, "type": row.auction_type,
        })
    city_label = city[0] if isinstance(city, list) and city else city
    query = {"q": q, "type": auction_type, "category": category, "region": region, "city": city_label, "date": date_range, "day": date_on, "horizon": horizon, "status": status}
    if near:
        query.update(near=near, radius=radius)
    if sort != "date":
        query["sort"] = sort
    query = {key: value for key, value in query.items() if value and not (key == "status" and value == "active")}
    filter_labels = {
        "q": f"Recherche : {q}",
        "type": MODE_LABELS.get(auction_type, auction_type),
        "category": category,
        "region": region,
        "city": f"Ville : {city_label}" if city_label else "",
        "near": f"Autour de {near}",
        "radius": f"Rayon : {radius} km",
        "date": {"today": "Aujourd’hui", "weekend": "Ce week-end", "1": "Dans les 24 heures", "7": "Dans les 7 jours", "30": "Dans les 30 jours", "90": "Dans les 90 jours"}.get(date_range, date_range),
        "day": f"Date : {date_on}" if date_on else "",
        "horizon": {"8-14": "Entre 8 et 14 jours", "15-30": "Entre 15 et 30 jours", "30-plus": "Après 30 jours"}.get(horizon, horizon),
        "status": {"finished": "Ventes terminées", "all": "Tous les statuts"}.get(status, ""),
    }
    active_filters = []
    for key in query:
        if key in {"radius", "sort"}:
            continue
        remaining = {name: value for name, value in query.items() if name != key}
        if key == "near":
            remaining.pop("radius", None)
        suffix = f"?{urlencode(remaining)}" if remaining else ""
        active_filters.append({
            "key": key,
            "label": f"{near} · {radius} km" if key == "near" else filter_labels.get(key) or str(query[key]),
            "remove_url": f"/{suffix}",
        })
    visible_pages: list[int | None] = []
    wanted_pages = sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)})
    for page_number in wanted_pages:
        if visible_pages and isinstance(visible_pages[-1], int) and page_number - visible_pages[-1] > 1:
            visible_pages.append(None)
        visible_pages.append(page_number)
    alternatives = []
    place = resolve_search_place(near) if near else None
    location_error = "Choisissez une commune dans les suggestions, ou précisez son code postal." if near and not place else ""
    place_choices = [{"label": choice["label"], "url": "/?" + urlencode({**query, "near": choice["label"]})}
                     for choice in search_places(near)] if location_error else []
    if total == 0 and status == "active" and not location_error:
        proposals = []
        if date_range or date_on or horizon:
            proposals.append(("Voir toutes les dates", {k: v for k, v in query.items() if k not in {"date", "day", "horizon"}}))
        if place and int(radius) < 100:
            proposals.append((f"Élargir à 100 km autour de {near}", {**query, "radius": "100"}))
        if city_label and not near and resolve_place(city_label):
            proposals.append((f"Chercher à 50 km autour de {city_label}", {**{k: v for k, v in query.items() if k != "city"}, "near": city_label, "radius": "50"}))
        if city_label or near or region:
            proposals.append(("Chercher dans toute la France", {k: v for k, v in query.items() if k not in {"city", "near", "radius", "region"}}))
        for label, values in proposals:
            cond = _conditions(values.get("q", ""), values.get("type", ""), values.get("category", ""),
                               values.get("region", ""), values.get("date", ""), "active", values.get("city", ""),
                               values.get("day", ""), values.get("horizon", ""),
                               near=values.get("near", ""), radius=values.get("radius", "50"), db=db)
            count = int(db.scalar(select(func.count(Auction.id)).where(*cond)) or 0)
            if count:
                alternatives.append({"label": label, "count": count, "url": "/?" + urlencode(values)})
    resolved_title = page_title or "Ventes aux enchères"
    resolved_intro = page_intro or "Repérez les prochains événements, puis vérifiez toujours les horaires et conditions auprès de la source officielle."
    if page > 1:
        resolved_title += f" — page {page}"
    pagination = _pagination_context(request, page)
    listing_jsonld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": resolved_title,
        "description": meta_description or resolved_intro,
        "url": pagination["canonical"],
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": total,
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": position,
                    "url": f"{settings.base_url}/encheres/{auction.id}/{auction.slug}",
                    "name": auction.title,
                }
                for position, auction in enumerate(auctions, start=1)
            ],
        },
    }
    structured_data: list[dict] = [listing_jsonld]
    if seo_landing and seo_landing.get("faq"):
        structured_data.append({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": item["question"],
                    "acceptedAnswer": {"@type": "Answer", "text": item["answer"]},
                }
                for item in seo_landing["faq"]
            ],
        })
    return _base_context(
        request,
        auctions=auctions,
        repeated_sale_titles=_repeated_titles(db),
        sort=sort, distances=distances, distance_available=bool(sort_place),
        compact_hero=request.url.path != "/" or bool(query) or page > 1,
        total=total,
        page=page,
        pages=pages,
        categories=categories,
        filter_categories=filter_categories,
        category_counts=dict(categories),
        regions=regions,
        filter_regions=filter_regions,
        stats=stats,
        selection_counts=selection_counts,
        last_update_at=last_update_at,
        map_points=map_points,
        filters={"q": q, "type": auction_type, "category": category, "region": region, "city": city_label, "date": date_range, "day": date_on, "horizon": horizon, "status": status, "near": near, "radius": radius},
        alternatives=alternatives, location_error=location_error, place_choices=place_choices,
        pagination_query=urlencode(query),
        active_filters=active_filters,
        quick_links=quick_search_links("/", query),
        page_numbers=visible_pages,
        page_title=resolved_title,
        page_intro=resolved_intro,
        meta_description=meta_description or resolved_intro,
        **pagination,
        listing_jsonld=json.dumps(structured_data, ensure_ascii=False).replace("</", "<\\/"),
        seo_landing=seo_landing,
        local_dates=[{
            "url": f"/encheres/{item.id}/{item.slug}", "title": item.title,
            "date": auction_search_metadata(item)["date"],
        } for item in db.scalars(select(Auction).where(*conditions).order_by(Auction.start_at, Auction.id).limit(3)).all()] if seo_landing else [],
        has_demo=any(auction.is_demo for auction in auctions),
    )


@app.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    q: str = "",
    type: str = "",
    category: str = "",
    region: str = "",
    city: str = "",
    near: str = Query("", max_length=120),
    radius: str = "50",
    date: str = "",
    day: str = "",
    horizon: str = "",
    status: str = "active",
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    if request.query_params.get("favoris") == "1":
        return RedirectResponse("/favoris", status_code=302)
    context = _listing_context(
        request, db, q=q, auction_type=type, category=category, region=region, city="" if near.strip() else city,
        date_range=date, date_on=day, horizon=horizon, status=status, page=page,
        near=near.strip(), radius=radius,
    )
    return templates.TemplateResponse(request, "home.html", context)


def _brocante_conditions(q: str = "", event_type: str = "", region: str = "", city: str = "", date_range: str = "") -> list:
    conditions = [
        func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) >= utcnow(),
        BrocanteEvent.listings.any(BrocanteListing.is_active.is_(True)),
    ]
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(or_(BrocanteEvent.title.ilike(pattern), BrocanteEvent.city.ilike(pattern), BrocanteEvent.organizer.ilike(pattern)))
    if event_type in BROCANTE_TYPE_LABELS:
        conditions.append(BrocanteEvent.event_type == event_type)
    if region:
        conditions.append(BrocanteEvent.region == region)
    if city:
        conditions.append(BrocanteEvent.city == city)
    if date_range in {"7", "30", "90"}:
        conditions.append(BrocanteEvent.start_at <= utcnow() + timedelta(days=int(date_range)))
    if date_range in {"today", "weekend", "7", "30", "90"}:
        # Validity periods are not proof that an event is open on those days.
        conditions.append(func.julianday(func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at)) - func.julianday(BrocanteEvent.start_at) < 8)
    if bounds := quick_date_bounds(date_range):
        conditions.extend((BrocanteEvent.start_at < bounds[1], func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) >= bounds[0]))
    return conditions


def _brocante_distances(db: Session, near: str, radius: str) -> tuple[dict[int, float], str]:
    if not near:
        return {}, ""
    if radius not in {"25", "50", "100"}:
        raise HTTPException(400, "Choisissez un rayon de 25, 50 ou 100 km.")
    place = resolve_search_place(near)
    if not place:
        return {}, "Ville introuvable ou ambiguë. Ajoutez le code postal."
    found: dict[int, float] = {}
    rows = db.execute(select(BrocanteEvent.id, BrocanteEvent.latitude, BrocanteEvent.longitude))
    for row in rows:
        try:
            latitude, longitude = float(row.latitude), float(row.longitude)
        except (TypeError, ValueError):
            continue
        distance = distance_km(place["lat"], place["lon"], latitude, longitude)
        if distance <= int(radius):
            found[row.id] = distance
    return found, ""


def _brocante_local_catalog(db: Session):
    rows = db.execute(select(
        BrocanteEvent.id, BrocanteEvent.region, BrocanteEvent.postal_code,
        BrocanteEvent.city, BrocanteEvent.start_at, BrocanteEvent.end_at,
    ).where(*_brocante_conditions())).all()
    return local_catalog(rows)


@app.get("/brocantes/region/{place_slug}", response_class=HTMLResponse)
@app.get("/brocantes/departement/{place_slug}", response_class=HTMLResponse)
@app.get("/brocantes", response_class=HTMLResponse)
def brocantes_page(
    request: Request, q: str = "", type: str = "", region: str = "", city: str = "",
    near: str = Query("", max_length=120), radius: str = "50", date: str = "",
    sort: str = "date", page: int = Query(1, ge=1), db: Session = Depends(get_db),
    place_slug: str = "", department: str = "",
):
    catalog = _brocante_local_catalog(db)
    landing = None
    if place_slug:
        kind = "region" if request.url.path.startswith("/brocantes/region/") else "departement"
        known_places = ({slugify(name): name for name in FRENCH_DEPARTMENTS_BY_REGION}
                        if kind == "region" else {slugify(name): name for name in departments().values()})
        if place_slug not in known_places:
            raise HTTPException(404)
        landing = catalog[kind].get(place_slug, {"label": known_places[place_slug], "name": known_places[place_slug], "ids": [], "precise": 0, "cities": {}, "kind": kind, "url": request.url.path})
        if kind == "region":
            region = landing["name"]
        else:
            department = place_slug
    conditions = _brocante_conditions(q, type, region, city, date)
    if department:
        if department not in {slugify(name) for name in departments().values()}:
            raise HTTPException(404)
        conditions.append(BrocanteEvent.id.in_(catalog["departement"].get(department, {}).get("ids", [])))
    distances, location_error = _brocante_distances(db, near.strip(), radius)
    if near.strip():
        conditions.append(BrocanteEvent.id.in_(distances))
    total = int(db.scalar(select(func.count(BrocanteEvent.id)).where(*conditions)) or 0)
    pages = max(1, ceil(total / settings.items_per_page))
    if not 1 <= page <= pages:
        raise HTTPException(404)
    broad_schedule = case((func.julianday(BrocanteEvent.end_at) - func.julianday(BrocanteEvent.start_at) >= 8, 1), else_=0)
    order = BrocanteEvent.start_at.asc()
    if sort == "newest":
        order = BrocanteEvent.first_seen_at.desc()
    elif sort == "distance" and distances:
        order = case(distances, value=BrocanteEvent.id, else_=10**9)
    query = select(BrocanteEvent).options(selectinload(BrocanteEvent.listings)).where(*conditions)
    events = db.scalars(query.order_by(broad_schedule, order, BrocanteEvent.id).offset((page - 1) * settings.items_per_page).limit(settings.items_per_page)).unique().all()
    base_conditions = _brocante_conditions()
    regions = db.execute(select(BrocanteEvent.region, func.count(BrocanteEvent.id)).where(*base_conditions, BrocanteEvent.region != "").group_by(BrocanteEvent.region).order_by(BrocanteEvent.region.asc())).all()
    types = db.execute(select(BrocanteEvent.event_type, func.count(BrocanteEvent.id)).where(*base_conditions).group_by(BrocanteEvent.event_type)).all()
    last_run = db.scalar(select(SourceRun).where(SourceRun.source_key == "datatourisme-brocantes").order_by(SourceRun.started_at.desc()).limit(1))
    map_rows = db.execute(select(
        BrocanteEvent.id, BrocanteEvent.slug, BrocanteEvent.title, BrocanteEvent.city,
        BrocanteEvent.latitude, BrocanteEvent.longitude, BrocanteEvent.event_type,
    ).where(*conditions).limit(5000))
    map_points = [{"id": event.id, "slug": event.slug, "title": event.title, "city": event.city, "latitude": event.latitude, "longitude": event.longitude, "type": event.event_type} for event in map_rows]
    filter_query = {key: value for key, value in {"q": q, "type": type, "region": region, "city": city, "department": department, "near": near.strip(), "radius": radius, "date": date, "sort": sort}.items() if value and not (key == "radius" and not near.strip()) and not (key == "sort" and value == "date")}
    page_title = (f"Brocantes et vide-greniers — {landing['label']}" if landing else "Brocantes et vide-greniers")
    intro = "Repérez les prochains événements, puis vérifiez toujours les horaires et conditions auprès de la source officielle."
    faqs = []
    if landing:
        local_cities = list(sorted(landing["cities"], key=lambda name: (-landing["cities"][name], name)))[:4]
        intro = f"Ce calendrier réunit {total} événement{'s' if total != 1 else ''} à venir ou en cours pour {landing['label']}. "
        if local_cities:
            intro += "Les communes représentées comprennent " + ", ".join(local_cities) + ". "
        intro += "Comparez les prochaines dates, les adresses et les horaires publiés par les organisateurs."
        faqs = [
            {"question": f"Comment trouver une brocante pour {landing['label']} ce week-end ?", "answer": "Sélectionnez « Ce week-end » dans la recherche. Seuls les événements disposant de jours précis sont proposés pour cette période. Les calendriers incomplets en sont exclus."},
            {"question": "Où consulter les horaires, tarifs et adresses ?", "answer": "Ouvrez la fiche de l’événement pour consulter les informations disponibles et le lien officiel. Vérifiez les conditions et une éventuelle annulation auprès de l’organisateur avant de partir."},
            {"question": "Pourquoi le nombre de brocantes change-t-il ?", "answer": "Le calendrier est actualisé automatiquement à partir de DATAtourisme. Les événements terminés disparaissent. Il couvre les événements transmis par les producteurs référencés et ne constitue pas un calendrier exhaustif."},
        ]
    faq_jsonld = json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": faq["question"], "acceptedAnswer": {"@type": "Answer", "text": faq["answer"]}} for faq in faqs]}, ensure_ascii=False).replace("<", "\\u003c") if faqs else ""
    pagination = _pagination_context(request, page)
    if landing and landing["precise"] < 3:
        pagination["noindex"] = True
    return templates.TemplateResponse(request, "brocantes.html", _base_context(
        request, events=events, total=total, pages=pages, page=page,
        page_numbers=list(range(max(1, page - 2), min(pages, page + 2) + 1)),
        regions=regions, type_counts=dict(types), distances=distances,
        filters={"q": q, "type": type, "region": region, "city": city, "department": department, "near": near.strip(), "radius": radius, "date": date},
        sort=sort, location_error=location_error, pagination_query=urlencode(filter_query), map_points=map_points,
        quick_links=quick_search_links("/brocantes", filter_query),
        source_ready=bool(settings.datatourisme_api_key), last_run=last_run,
        **pagination,
        page_title=f"{page_title}{f' — page {page}' if page > 1 else ''} — {settings.site_name}", brocante_heading=page_title, brocante_intro=intro, local_landing=landing,
        local_places=published_places(catalog), local_faqs=faqs, local_faq_jsonld=faq_jsonld,
        local_dates=[{
            "url": f"/brocantes/{item.id}/{item.slug}", "title": f"{item.title} — {item.city}",
            "date": brocante_dates(item)["label"],
        } for item in db.scalars(select(BrocanteEvent).where(*conditions, broad_schedule == 0).order_by(BrocanteEvent.start_at, BrocanteEvent.id).limit(3)).all()] if landing else [],
        meta_description=(f"Brocantes et vide-greniers : {landing['label']}. Prochaines dates, communes, horaires et liens officiels pour préparer votre visite." if landing else "Trouvez les prochaines brocantes et vide-greniers en France par date, ville et région, avec un lien vers la source officielle."),
    ))


@app.get("/brocantes/{event_id}/{slug}", response_class=HTMLResponse)
def brocante_detail(request: Request, event_id: int, slug: str, db: Session = Depends(get_db)):
    event = db.scalar(select(BrocanteEvent).options(selectinload(BrocanteEvent.listings)).where(
        BrocanteEvent.id == event_id, func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) >= utcnow()
    ))
    if not event:
        raise HTTPException(404)
    if slug != event.slug:
        return RedirectResponse(f"/brocantes/{event.id}/{event.slug}", status_code=301)
    canonical = f"{settings.base_url}/brocantes/{event.id}/{event.slug}"
    location = ", ".join(part for part in [event.address, event.postal_code, event.city] if part)
    event_jsonld = {
        "@context": "https://schema.org", "@type": "Event", "name": event.title,
        "eventStatus": "https://schema.org/EventScheduled",
        "startDate": structured_date(event.start_at, event.start_time_known),
        "endDate": structured_date(event.end_at, False) if event.end_at else None,
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": {"@type": "Place", "name": event.venue_name or event.city, "address": location},
        "organizer": {"@type": "Organization", "name": event.organizer} if event.organizer and event.organizer != event.producer_name else None,
        "url": canonical,
        "description": brocante_description(event),
        "sameAs": event.website_url or None,
    }
    if event.has_broad_schedule:
        event_jsonld = {"@context": "https://schema.org", "@type": "WebPage", "name": event.title, "url": canonical}
    search_metadata = brocante_search_metadata(event)
    return templates.TemplateResponse(request, "brocante_detail.html", _base_context(
        request, event=event, canonical=canonical,
        event_description=brocante_description(event),
        itinerary_url=itinerary_url(event.address, event.city, event.postal_code),
        event_jsonld=json.dumps({key: value for key, value in event_jsonld.items() if value is not None}, ensure_ascii=False).replace("</", "<\\/"),
        page_title=f"{search_metadata['title']} — {settings.site_name}",
        meta_description=search_metadata["description"][:220],
    ))


@app.get("/calendrier/brocantes/{event_id}.ics", response_class=Response)
def brocante_calendar(event_id: int, db: Session = Depends(get_db)):
    event = db.scalar(select(BrocanteEvent).where(BrocanteEvent.id == event_id, *_brocante_conditions()))
    if not event:
        raise HTTPException(404)
    if event.has_broad_schedule:
        raise HTTPException(409, "Les jours précis doivent être confirmés avant l’ajout au calendrier.")
    body = brocante_calendar_content(event, f"{settings.base_url}/brocantes/{event.id}/{event.slug}")
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="brocante-{event.id}.ics"'})


def _resolve_distinct_slug(db: Session, column, wanted_slug: str, known_labels=()) -> str | None:
    for value in db.scalars(select(column).where(column != "").distinct()).all():
        if slugify(value) == wanted_slug:
            return value
    # Les guides et bilans mensuels restent en ligne après la dernière vente.
    return next((label for label in known_labels if slugify(label) == wanted_slug), None)


@app.get("/categorie/{category_slug}", response_class=HTMLResponse)
def category_page(request: Request, category_slug: str, page: int = 1, db: Session = Depends(get_db)):
    category = _resolve_distinct_slug(db, Auction.category, category_slug, CATEGORY_DESCRIPTIONS)
    if not category:
        raise HTTPException(404)
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    top_regions = db.execute(
        select(Auction.region, func.count(Auction.id)).where(
            active, active_listing, Auction.category == category, Auction.region != ""
        ).group_by(Auction.region).order_by(func.count(Auction.id).desc()).limit(5)
    ).all()
    related_guides = [
        {"url": "/guides/acheter-aux-encheres", "label": "Bien acheter aux enchères"},
        {"url": "/guides/frais-et-conditions", "label": "Comprendre les frais"},
    ]
    if category == "Véhicules":
        related_guides.insert(0, {"url": "/guides/acheter-vehicule", "label": "Acheter un véhicule aux enchères"})
    if category in {"Ventes publiques", "Ventes judiciaires"}:
        related_guides.insert(0, {"url": "/guides/ventes-judiciaires-et-publiques", "label": "Ventes judiciaires et publiques"})
    seo_landing = {
        "kind": "catégorie", "label": category,
        "description": category_description(category),
        "related_title": "Régions où cette catégorie est représentée",
        "related_links": [{"url": f"/region/{slugify(name)}", "label": name, "count": count} for name, count in top_regions],
        "guide_links": related_guides,
        "faq": [
            {"question": f"Où trouver les détails d'une vente {category.lower()} ?", "answer": "Chaque fiche Enchères Radar renvoie vers l'annonce officielle. Le catalogue, les lots, les photographies et les conditions restent chez l'organisateur."},
            {"question": "Les ventes affichées sont-elles mises à jour ?", "answer": "Oui. Les sources actives sont relues automatiquement et les ventes terminées sont retirées de la base."},
            {"question": "Comment comparer les frais ?", "answer": "Il faut ouvrir les conditions officielles de chaque vente. Les frais acheteur, taxes, frais de plateforme et modalités de retrait peuvent varier."},
        ],
    }
    context = _listing_context(
        request, db, category=category, page=page,
        page_title=f"Ventes aux enchères {category.lower()} en France",
        page_intro=f"Découvrez les ventes {category.lower()} en cours ou à venir, puis consultez l'annonce officielle de chaque organisateur.",
        meta_description=f"Découvrez les ventes aux enchères {category.lower()} actuellement annoncées en France. Dates, villes, organisateurs et liens vers les sources officielles.",
        seo_landing=seo_landing,
    )
    context["noindex"] = context["noindex"] or context["total"] < 1
    return templates.TemplateResponse(request, "home.html", context)


@app.get("/region/{region_slug}", response_class=HTMLResponse)
def region_page(request: Request, region_slug: str, page: int = 1, db: Session = Depends(get_db)):
    region = _resolve_distinct_slug(db, Auction.region, region_slug, REGION_DESCRIPTIONS)
    if not region:
        raise HTTPException(404)
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    top_cities = db.execute(
        select(Auction.city, func.count(Auction.id)).where(
            active, active_listing, Auction.region == region, Auction.city != ""
        ).group_by(Auction.city).order_by(func.count(Auction.id).desc()).limit(6)
    ).all()
    top_categories = db.execute(
        select(Auction.category, func.count(Auction.id)).where(
            active, active_listing, Auction.region == region, Auction.category != ""
        ).group_by(Auction.category).order_by(func.count(Auction.id).desc()).limit(5)
    ).all()
    seo_landing = {
        "kind": "région", "label": region,
        "description": region_description(region),
        "related_title": "Villes actuellement représentées",
        "related_links": [{"url": f"/ville/{slugify(name)}", "label": name, "count": count} for name, count in top_cities if clean_city(name)],
        "secondary_title": "Catégories actives dans la région",
        "secondary_links": [{"url": f"/categorie/{slugify(name)}", "label": name, "count": count} for name, count in top_categories],
        "guide_links": [
            {"url": "/guides/acheter-aux-encheres", "label": "Bien acheter aux enchères"},
            {"url": "/guides/encherir-en-ligne", "label": "Enchérir en ligne"},
            {"url": "/outils/calculateur-cout", "label": "Calculer le coût total"},
        ],
        "faq": [
            {"question": f"Quelles ventes aux enchères sont affichées en {region} ?", "answer": "La page affiche les ventes en cours ou à venir trouvées dans les sources actives, en salle, en ligne ou en format hybride."},
            {"question": "Comment vérifier le lieu et l'heure ?", "answer": "Ouvrez toujours le lien de la source officielle avant de vous déplacer. Une vente peut être modifiée, reportée ou annulée par son organisateur."},
            {"question": "Pourquoi certaines villes ne sont-elles pas affichées ?", "answer": "Une ville apparaît seulement lorsqu'une vente active et une source exploitable sont disponibles. Enchères Radar n'invente pas de couverture locale."},
        ],
    }
    context = _listing_context(
        request, db, region=region, page=page,
        page_title=f"Ventes aux enchères en {region} : calendrier à venir",
        page_intro=f"Ventes en salle, en ligne et hybrides actuellement annoncées en {region}.",
        meta_description=f"Consultez les ventes aux enchères à venir en {region} : dates, villes, catégories, organisateurs et liens vers les annonces officielles.",
        seo_landing=seo_landing,
    )
    context["noindex"] = context["noindex"] or context["total"] < 1
    return templates.TemplateResponse(request, "home.html", context)


@app.get("/ville/{city_slug}", response_class=HTMLResponse)
def city_page(request: Request, city_slug: str, page: int = 1, db: Session = Depends(get_db)):
    city_values = [
        value for value in db.scalars(select(Auction.city).where(Auction.city != "").distinct()).all()
        if clean_city(value) and slugify(value) == city_slug
    ]
    permanent = PERMANENT_AUCTION_CITIES.get(city_slug)
    if not city_values and permanent is None:
        raise HTTPException(404)
    city = permanent[0] if permanent else city_values[0]
    city_values = city_values or [city]
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    city_condition = Auction.city.in_(city_values)
    city_total = int(db.scalar(
        select(func.count(Auction.id)).where(active, active_listing, city_condition)
    ) or 0)
    top_categories = db.execute(
        select(Auction.category, func.count(Auction.id)).where(
            active, active_listing, city_condition, Auction.category != ""
        ).group_by(Auction.category).order_by(func.count(Auction.id).desc()).limit(5)
    ).all()
    regions = db.execute(
        select(Auction.region, func.count(Auction.id)).where(
            active, active_listing, city_condition, Auction.region != ""
        ).group_by(Auction.region).order_by(func.count(Auction.id).desc()).limit(2)
    ).all()
    organizers = int(db.scalar(
        select(func.count(func.distinct(Auction.house_name))).where(
            active, active_listing, city_condition, Auction.house_name != ""
        )
    ) or 0)
    category_text = ", ".join(name.lower() for name, _count in top_categories[:3])
    region_text = regions[0][0] if regions else (permanent[1] if permanent else "sa région")
    description = (
        f"Cette page rassemble les ventes aux enchères actuellement annoncées à {city}, "
        f"en {region_text}."
        + (f" Les catégories les plus représentées sont {category_text}." if category_text else "")
        + f" {organizers} organisateur{'s' if organizers != 1 else ''} "
          f"{'sont' if organizers != 1 else 'est'} actuellement identifié{'s' if organizers != 1 else ''}."
    )
    if not city_total:
        description = (
            f"Aucune vente annoncée à {city} pour le moment. "
            "Les prochaines dates apparaîtront ici dès leur publication par les organisateurs."
        )
    seo_landing = {
        "kind": "ville", "label": city,
        "heading": f"Comprendre les ventes aux enchères à {city}",
        "faq_heading": f"Questions sur les ventes aux enchères à {city}",
        "description": description,
        "related_title": "Catégories actuellement représentées",
        "related_links": [
            {"url": f"/categorie/{slugify(name)}", "label": name, "count": count}
            for name, count in top_categories
        ],
        "secondary_title": "Région associée",
        "secondary_links": [
            {"url": f"/region/{slugify(name)}", "label": name, "count": count}
            for name, count in regions
        ],
        "guide_links": [
            {"url": "/guides/acheter-aux-encheres", "label": "Bien acheter aux enchères"},
            {"url": "/guides/frais-et-conditions", "label": "Comprendre les frais"},
            {"url": "/outils/calculateur-cout", "label": "Calculer le coût total"},
        ],
        "faq": [
            {"question": f"Quelles ventes sont affichées à {city} ?", "answer": "La page affiche uniquement les ventes en cours ou à venir trouvées dans les sources actives."},
            {"question": f"Comment participer à une vente à {city} ?", "answer": "Ouvrez l'annonce officielle pour vérifier le format, l'adresse, les horaires, l'inscription et les conditions de participation."},
            {"question": "Pourquoi le nombre de ventes change-t-il ?", "answer": "Les sources sont relues automatiquement. Les nouvelles ventes sont ajoutées et les ventes terminées sont supprimées de la base."},
        ],
    }
    context = _listing_context(
        request, db, city=city_values, page=page,
        page_title=("Prochaines ventes aux enchères à Lyon – Calendrier"
                    if city_slug == "lyon" else f"Ventes aux enchères à {city}"),
        page_intro=f"Dates, organisateurs et annonces officielles à {city}." if city_total else description,
        meta_description=(f"Découvrez les ventes aux enchères à venir à {city}. Dates, catégories, organisateurs et liens directs vers les annonces officielles."
                          if city_total else description),
        seo_landing=seo_landing if city_total >= 1 or permanent else None,
    )
    context["noindex"] = context["noindex"] or (not permanent and context["total"] < 1)
    context["show_dates_first"] = city_slug == "lyon"
    if permanent and not city_total:
        context["empty_city"] = city
        if db.scalar(select(Auction.id).where(active, active_listing, Auction.region == permanent[1]).limit(1)):
            context["local_region_url"] = f"/region/{slugify(permanent[1])}"
        context["local_nearby_url"] = "/?" + urlencode({"near": city, "radius": "50"}) + "#ventes"
        # Sélection distincte du total, de la carte et du flux de la ville.
        place = resolve_place(city)
        distances = nearby_distances(db, place, 50) if place else {}
        context["nearby_distances"] = distances
        context["nearby_sales"] = db.scalars(
            select(Auction).where(active, active_listing, Auction.id.in_(distances))
            .order_by(Auction.start_at, Auction.id).limit(4)
        ).all() if distances else []
    return templates.TemplateResponse(request, "home.html", context)


def _directory_counts(db: Session, column) -> list[tuple[str, int]]:
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    grouped: dict[str, list] = {}
    for value, count in db.execute(
        select(column, func.count(Auction.id))
        .where(active, active_listing, column != "")
        .group_by(column)
    ):
        if column is Auction.city and not clean_city(value):
            continue
        key = slugify(value)
        if key not in grouped:
            grouped[key] = [value, 0]
        grouped[key][1] += int(count)
    return sorted(((value, count) for value, count in grouped.values()), key=lambda item: slugify(item[0]))


@app.get("/villes", response_class=HTMLResponse)
def cities_directory(request: Request, db: Session = Depends(get_db)):
    entries_by_slug = {slugify(city): (city, count) for city, count in _directory_counts(db, Auction.city)}
    for slug, (city, _region) in PERMANENT_AUCTION_CITIES.items():
        entries_by_slug.setdefault(slug, (city, 0))
    entries = [entry for _, entry in sorted(entries_by_slug.items())]
    return templates.TemplateResponse(request, "directory.html", _base_context(
        request, entries=entries, item_kind="ville", item_kind_plural="villes",
        title="Toutes les villes représentées",
        intro="Choisissez une ville pour afficher ses ventes en cours ou à venir.",
        canonical=f"{settings.base_url}/villes",
        page_title=f"Villes des ventes aux enchères — {settings.site_name}",
    ))


@app.get("/regions", response_class=HTMLResponse)
def regions_directory(request: Request, db: Session = Depends(get_db)):
    entries = _directory_counts(db, Auction.region)
    return templates.TemplateResponse(request, "directory.html", _base_context(
        request, entries=entries, item_kind="region", item_kind_plural="régions",
        title="Toutes les régions couvertes",
        intro="Choisissez une région pour afficher ses ventes en cours ou à venir.",
        canonical=f"{settings.base_url}/regions",
        page_title=f"Régions des ventes aux enchères — {settings.site_name}",
    ))


@app.get("/encheres/{auction_id}/{slug}", response_class=HTMLResponse)
def auction_detail(request: Request, auction_id: int, slug: str, db: Session = Depends(get_db)):
    auction = db.scalar(
        select(Auction).options(selectinload(Auction.listings)).where(Auction.id == auction_id)
    )
    if not auction:
        raise HTTPException(404)
    if slug != auction.slug:
        return RedirectResponse(f"/encheres/{auction.id}/{auction.slug}", status_code=301)
    similar = db.scalars(
        select(Auction).options(selectinload(Auction.listings))
        .where(
            Auction.id != auction.id,
            Auction.category == auction.category,
            Auction.status.in_(["upcoming", "live"]),
            Auction.listings.any(AuctionListing.is_active.is_(True)),
        )
        .order_by(Auction.start_at.asc()).limit(4)
    ).unique().all()
    same_city = []
    if auction.city:
        similar_ids = [item.id for item in similar]
        same_city = db.scalars(
            select(Auction).options(selectinload(Auction.listings))
            .where(
                Auction.id != auction.id,
                Auction.id.not_in(similar_ids) if similar_ids else Auction.id != auction.id,
                func.lower(Auction.city) == auction.city.lower(),
                Auction.status.in_(["upcoming", "live"]),
                Auction.listings.any(AuctionListing.is_active.is_(True)),
            )
            .order_by(Auction.start_at.asc()).limit(4)
        ).unique().all()
    last_verified_at = max(
        (ensure_utc(listing.last_seen_at) for listing in auction.listings if listing.is_active),
        default=None,
    )
    location = ", ".join(part for part in [auction.postal_code, auction.city, auction.country] if part)
    category_label = (auction.category or "vente aux enchères").lower()
    if auction.city:
        meta_description = (
            f"Vente aux enchères {category_label} à {auction.city}. "
            "Consultez la date, l’organisateur, les modalités et le lien vers l’annonce officielle."
        )
    else:
        meta_description = (
            f"Vente aux enchères {category_label}. "
            "Consultez la date, l’organisateur, les modalités et le lien vers l’annonce officielle."
        )
    search_metadata = auction_search_metadata(auction)
    meta_description = f"{search_metadata['date']}. {meta_description}"
    event_jsonld = {
        "@context": "https://schema.org",
        "@type": "Event",
        "eventStatus": "https://schema.org/EventScheduled",
        "name": auction.title,
        "description": meta_description,
        "startDate": structured_date(auction.start_at, auction.start_time_known),
        "endDate": structured_date(auction.end_at, auction.end_time_known) if auction.end_at and not auction.end_is_estimated else None,
        "eventAttendanceMode": {
            "online": "https://schema.org/OnlineEventAttendanceMode",
            "physical": "https://schema.org/OfflineEventAttendanceMode",
            "hybrid": "https://schema.org/MixedEventAttendanceMode",
        }.get(auction.auction_type),
        "location": {"@type": "Place", "name": auction.venue_name or auction.city, "address": location},
        "organizer": organizer_metadata(auction.house_name, auction.listings, load_sources()),
        "url": f"{settings.base_url}/encheres/{auction.id}/{auction.slug}",
    }
    event_jsonld = {key: value for key, value in event_jsonld.items() if value is not None}
    if auction.date_role == "closing":
        event_jsonld["endDate"] = event_jsonld.pop("startDate")
    return templates.TemplateResponse(request, "detail.html", _base_context(
        request,
        auction=auction,
        organizer_url=(event_jsonld.get("organizer") or {}).get("url", ""),
        itinerary_url=itinerary_url(auction.venue_name, clean_city(auction.city), auction.postal_code) if auction.auction_type != "online" else "",
        repeated_sale_titles=_repeated_titles(db),
        similar=similar,
        same_city=same_city,
        last_verified_at=last_verified_at,
        event_jsonld=json.dumps(event_jsonld, ensure_ascii=False).replace("</", "<\\/"),
        canonical=f"{settings.base_url}/encheres/{auction.id}/{auction.slug}",
        page_title=f"{search_metadata['title']} — {settings.site_name}",
        meta_description=meta_description,
    ))


@app.get("/calendrier/encheres/{auction_id}.ics", response_class=Response)
def auction_calendar(auction_id: int, db: Session = Depends(get_db)):
    auction = db.get(Auction, auction_id)
    if auction is None or auction.status not in {"upcoming", "live"}:
        raise HTTPException(404)

    def ics_escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    start = ensure_utc(auction.start_at)
    dates = [f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}"]
    if not auction.start_time_known:
        start_day = to_paris(start).date()
        end_day = to_paris(auction.end_at).date() if auction.end_at and not auction.end_is_estimated else start_day
        dates = [f"DTSTART;VALUE=DATE:{start_day:%Y%m%d}", f"DTEND;VALUE=DATE:{end_day + timedelta(days=1):%Y%m%d}"]
    elif auction.end_at and not auction.end_is_estimated and auction.end_time_known and auction.date_role != "closing":
        dates.append(f"DTEND:{ensure_utc(auction.end_at).strftime('%Y%m%dT%H%M%SZ')}")
    detail_url = f"{settings.base_url}/encheres/{auction.id}/{auction.slug}"
    location = ", ".join(part for part in [auction.venue_name, auction.city, auction.postal_code] if part)
    body = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Encheres Radar//FR", "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT", f"UID:vente-{auction.id}@encheresradar.fr",
        f"DTSTAMP:{utcnow().strftime('%Y%m%dT%H%M%SZ')}",
        *dates,
        f"SUMMARY:{ics_escape(date_label(auction) + ' — ' + auction.title)}", f"LOCATION:{ics_escape(location)}",
        f"DESCRIPTION:{ics_escape('Vérifier les informations et conditions sur la source officielle.')}",
        f"URL:{detail_url}", "END:VEVENT", "END:VCALENDAR", "",
    ])
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="enchere-{auction.id}.ics"'},
    )


@app.get("/observatoire", response_class=HTMLResponse)
def observatory(request: Request, db: Session = Depends(get_db)):
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    now = utcnow()
    total = int(db.scalar(select(func.count(Auction.id)).where(active, active_listing)) or 0)
    modes = db.execute(select(Auction.auction_type, func.count(Auction.id)).where(active, active_listing).group_by(Auction.auction_type)).all()
    categories = db.execute(select(Auction.category, func.count(Auction.id)).where(active, active_listing).group_by(Auction.category).order_by(func.count(Auction.id).desc()).limit(10)).all()
    regions = db.execute(select(Auction.region, func.count(Auction.id)).where(active, active_listing, Auction.region != "").group_by(Auction.region).order_by(func.count(Auction.id).desc()).limit(10)).all()
    cities = db.execute(select(Auction.city, func.count(Auction.id)).where(active, active_listing, Auction.city != "").group_by(Auction.city).order_by(func.count(Auction.id).desc()).limit(10)).all()
    active_auctions = db.scalars(select(Auction).where(active, active_listing).order_by(Auction.start_at.asc())).all()
    starts = [(auction, ensure_utc(auction.start_at)) for auction in active_auctions]
    paris_today = to_paris(now).date()
    today_auctions = [auction for auction, start in starts if to_paris(start).date() == paris_today]
    next_7_auctions = [auction for auction, start in starts if now <= start <= now + timedelta(days=7)]
    next_30_auctions = [auction for auction, start in starts if now <= start <= now + timedelta(days=30)]
    today_count = len(today_auctions)
    next_7 = len(next_7_auctions)
    next_30 = len(next_30_auctions)
    city_count = len({clean_city(auction.city).casefold() for auction, _start in starts if clean_city(auction.city)})
    cities = [(city, count) for city, count in cities if clean_city(city)]
    region_count = len({auction.region.strip().casefold() for auction, _start in starts if auction.region.strip()})
    organizer_count = len({auction.house_name.strip().casefold() for auction, _start in starts if auction.house_name.strip()})
    source_count = int(db.scalar(select(func.count(func.distinct(AuctionListing.source_key))).where(AuctionListing.is_active.is_(True))) or 0)

    def selection_url(auctions: list[Auction], fallback: str) -> str:
        if len(auctions) == 1:
            auction = auctions[0]
            return f"/encheres/{auction.id}/{auction.slug}"
        return fallback

    metric_urls = {
        "total": "/#ventes",
        "today": selection_url(today_auctions, f"/?day={paris_today.isoformat()}#ventes"),
        "next_7": selection_url(next_7_auctions, "/?date=7#ventes"),
        "cities": "/villes",
        "regions": "/regions",
        "sources": "/sources",
    }

    daily_counts = Counter(
        to_paris(start).date() for _auction, start in starts
        if paris_today <= to_paris(start).date() < paris_today + timedelta(days=14)
    )
    daily_auctions: dict = {}
    for auction, start in starts:
        daily_auctions.setdefault(to_paris(start).date(), []).append(auction)
    short_days = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
    calendar_days = []
    calendar_max = max(daily_counts.values(), default=1)
    for offset in range(14):
        day = paris_today + timedelta(days=offset)
        count = daily_counts.get(day, 0)
        calendar_days.append({
            "date": day.isoformat(),
            "label": "Aujourd’hui" if offset == 0 else f"{short_days[day.weekday()]} {day.day:02d}/{day.month:02d}",
            "count": count,
            "percent": round(count * 100 / calendar_max) if count else 0,
            "url": selection_url(daily_auctions.get(day, []), f"/?day={day.isoformat()}#ventes") if count else "",
        })

    horizon_groups = [
        ("En cours", [auction for auction, _start in starts if auction.status == "live"], "/?status=live#ventes"),
        ("Dans les 7 jours", next_7_auctions, "/?date=7#ventes"),
        ("Entre 8 et 14 jours", [auction for auction, start in starts if now + timedelta(days=7) < start <= now + timedelta(days=14)], "/?horizon=8-14#ventes"),
        ("Entre 15 et 30 jours", [auction for auction, start in starts if now + timedelta(days=14) < start <= now + timedelta(days=30)], "/?horizon=15-30#ventes"),
        ("Après 30 jours", [auction for auction, start in starts if start > now + timedelta(days=30)], "/?horizon=30-plus#ventes"),
    ]
    horizon_counts = [(label, len(auctions)) for label, auctions, _url in horizon_groups]
    horizon_max = max((count for _label, count in horizon_counts), default=1) or 1
    horizons = [{
        "label": label, "count": len(auctions),
        "percent": round(len(auctions) * 100 / horizon_max),
        "url": selection_url(auctions, url),
    } for label, auctions, url in horizon_groups]
    mode_stats = [{
        "key": mode, "label": MODE_LABELS.get(mode, mode), "count": count,
        "percent": round(count * 100 / total) if total else 0,
        "url": f"/?type={mode}#ventes",
    } for mode, count in modes]
    busiest_day = max(calendar_days, key=lambda day: day["count"]) if calendar_days else None
    monthly_snapshots = db.scalars(
        select(ObservatoryMonthlySnapshot).order_by(ObservatoryMonthlySnapshot.month.desc()).limit(12)
    ).all()
    newly_detected_count = int(db.scalar(
        select(func.count(Auction.id)).where(active, active_listing, Auction.first_seen_at >= now - timedelta(days=7))
    ) or 0)
    newly_detected = db.scalars(
        select(Auction).options(selectinload(Auction.listings))
        .where(active, active_listing, Auction.first_seen_at >= now - timedelta(days=7))
        .order_by(Auction.first_seen_at.desc()).limit(6)
    ).unique().all()
    monthly_trend = None
    rising_categories = []
    if len(monthly_snapshots) >= 2:
        current_snapshot, previous_snapshot = monthly_snapshots[0], monthly_snapshots[1]
        monthly_trend = {
            "current_month": current_snapshot.month,
            "previous_month": previous_snapshot.month,
            "total": current_snapshot.total - previous_snapshot.total,
            "cities": current_snapshot.city_count - previous_snapshot.city_count,
            "sources": current_snapshot.source_count - previous_snapshot.source_count,
        }
        current_categories = dict(json.loads(current_snapshot.categories_json))
        previous_categories = dict(json.loads(previous_snapshot.categories_json))
        rising_categories = sorted(
            ((name, count, count - int(previous_categories.get(name, 0))) for name, count in current_categories.items()),
            key=lambda item: (item[2], item[1]), reverse=True,
        )[:5]
    return templates.TemplateResponse(request, "observatory.html", _base_context(
        request, total=total, modes=modes, categories=categories, regions=regions,
        cities=cities, today_count=today_count, next_7=next_7, next_30=next_30,
        city_count=city_count, region_count=region_count, organizer_count=organizer_count,
        source_count=source_count, calendar_days=calendar_days, horizons=horizons,
        mode_stats=mode_stats, busiest_day=busiest_day, metric_urls=metric_urls,
        monthly_snapshots=monthly_snapshots,
        newly_detected_count=newly_detected_count, newly_detected=newly_detected,
        monthly_trend=monthly_trend, rising_categories=rising_categories,
        canonical=f"{settings.base_url}/observatoire",
        page_title=f"Observatoire des enchères — {settings.site_name}",
    ))


@app.get("/observatoire/mois/{month}", response_class=HTMLResponse)
def observatory_month(request: Request, month: str, db: Session = Depends(get_db)):
    if not re.fullmatch(r"20\d{2}-(?:0[1-9]|1[0-2])", month):
        raise HTTPException(404)
    snapshot = db.get(ObservatoryMonthlySnapshot, month)
    if snapshot is None:
        raise HTTPException(404)
    year, month_number = (int(part) for part in month.split("-"))
    month_label = f"{MONTH_LABELS[month_number - 1]} {year}"
    modes = json.loads(snapshot.modes_json)
    categories = json.loads(snapshot.categories_json)
    regions = json.loads(snapshot.regions_json)
    previous_snapshot = db.scalar(
        select(ObservatoryMonthlySnapshot)
        .where(ObservatoryMonthlySnapshot.month < month)
        .order_by(ObservatoryMonthlySnapshot.month.desc()).limit(1)
    )
    comparison = None
    category_changes = []
    if previous_snapshot is not None:
        comparison = {
            "month": previous_snapshot.month,
            "total": snapshot.total - previous_snapshot.total,
            "cities": snapshot.city_count - previous_snapshot.city_count,
            "regions": snapshot.region_count - previous_snapshot.region_count,
            "sources": snapshot.source_count - previous_snapshot.source_count,
        }
        previous_categories = dict(json.loads(previous_snapshot.categories_json))
        category_changes = sorted(
            ((name, count, count - int(previous_categories.get(name, 0))) for name, count in categories),
            key=lambda item: (item[2], item[1]), reverse=True,
        )
    dominant_category = categories[0] if categories else None
    dominant_region = regions[0] if regions else None
    summary = (
        f"Au {format_fr_datetime(snapshot.captured_at)}, Enchères Radar recensait "
        f"{snapshot.total} ventes actives dans {snapshot.region_count} régions et "
        f"{snapshot.city_count} villes."
    )
    if dominant_category:
        summary += f" La catégorie la plus représentée était {dominant_category[0]} avec {dominant_category[1]} ventes."
    if dominant_region:
        summary += f" La région la plus présente était {dominant_region[0]} avec {dominant_region[1]} ventes."
    canonical = f"{settings.base_url}/observatoire/mois/{month}"
    monthly_jsonld = {
        "@context": "https://schema.org", "@type": "Dataset",
        "name": f"Ventes aux enchères en France — {month_label}",
        "description": summary, "url": canonical,
        "dateModified": ensure_utc(snapshot.captured_at).date().isoformat(),
    }
    return templates.TemplateResponse(request, "observatory_month.html", _base_context(
        request, snapshot=snapshot, month_label=month_label, summary=summary,
        modes=modes, categories=categories, regions=regions,
        previous_snapshot=previous_snapshot, comparison=comparison, category_changes=category_changes,
        canonical=canonical,
        page_title=f"Ventes aux enchères en France en {month_label} — {settings.site_name}",
        meta_description=summary,
        monthly_jsonld=json.dumps(monthly_jsonld, ensure_ascii=False).replace("</", "<\\/"),
    ))


def _observatory_segment(
    request: Request,
    db: Session,
    *,
    segment_kind: str,
    segment_label: str,
) -> dict:
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    segment_condition = (
        Auction.region == segment_label if segment_kind == "région" else Auction.category == segment_label
    )
    conditions = (active, active_listing, segment_condition)
    auctions = db.scalars(
        select(Auction).options(selectinload(Auction.listings)).where(*conditions)
        .order_by(Auction.start_at.asc()).limit(12)
    ).unique().all()
    all_auctions = db.scalars(select(Auction).where(*conditions).order_by(Auction.start_at.asc())).all()
    total = len(all_auctions)
    now = utcnow()
    next_30 = sum(1 for auction in all_auctions if now <= ensure_utc(auction.start_at) <= now + timedelta(days=30))
    source_count = int(db.scalar(
        select(func.count(func.distinct(AuctionListing.source_key))).join(Auction).where(
            AuctionListing.is_active.is_(True), segment_condition, active
        )
    ) or 0)
    cities = db.execute(
        select(Auction.city, func.count(Auction.id)).where(*conditions, Auction.city != "")
        .group_by(Auction.city).order_by(func.count(Auction.id).desc()).limit(8)
    ).all()
    if segment_kind == "région":
        primary = db.execute(
            select(Auction.category, func.count(Auction.id)).where(*conditions, Auction.category != "")
            .group_by(Auction.category).order_by(func.count(Auction.id).desc()).limit(8)
        ).all()
        primary_title = "Catégories les plus représentées"
        primary_items = [{"label": name, "count": count, "url": f"/observatoire/categorie/{slugify(name)}"} for name, count in primary]
        sales_url = f"/region/{slugify(segment_label)}"
        dominant_text = f" La catégorie la plus représentée est {primary[0][0]} avec {primary[0][1]} vente{'s' if primary[0][1] != 1 else ''}." if primary else ""
        page_heading = f"Tendances des ventes aux enchères en {segment_label}"
    else:
        primary = db.execute(
            select(Auction.region, func.count(Auction.id)).where(*conditions, Auction.region != "")
            .group_by(Auction.region).order_by(func.count(Auction.id).desc()).limit(8)
        ).all()
        primary_title = "Régions les plus représentées"
        primary_items = [{"label": name, "count": count, "url": f"/observatoire/region/{slugify(name)}"} for name, count in primary]
        sales_url = f"/categorie/{slugify(segment_label)}"
        dominant_text = f" La région la plus représentée est {primary[0][0]} avec {primary[0][1]} vente{'s' if primary[0][1] != 1 else ''}." if primary else ""
        page_heading = f"Tendances des ventes aux enchères {segment_label.lower()}"
    city_text = f" {cities[0][0]} est la ville la plus présente dans cette sélection." if cities else ""
    segment_summary = (
        f"{total} vente{'s' if total != 1 else ''} active{'s' if total != 1 else ''} "
        f"sont actuellement référencées pour cette {segment_kind}. "
        f"{next_30} sont annoncées dans les 30 prochains jours."
        f"{dominant_text}{city_text}"
    )
    path_kind = "region" if segment_kind == "région" else "categorie"
    canonical = f"{settings.base_url}/observatoire/{path_kind}/{slugify(segment_label)}"
    segment_jsonld = {
        "@context": "https://schema.org", "@type": "CollectionPage",
        "name": page_heading, "description": segment_summary, "url": canonical,
        "dateModified": utcnow().date().isoformat(),
    }
    return _base_context(
        request, segment_kind=segment_kind, segment_label=segment_label,
        page_heading=page_heading, segment_summary=segment_summary,
        total=total, next_30=next_30, source_count=source_count,
        primary_title=primary_title, primary_items=primary_items,
        city_items=[{"label": name, "count": count} for name, count in cities],
        auctions=auctions, sales_url=sales_url, canonical=canonical,
        page_title=f"{page_heading} — {settings.site_name}",
        meta_description=segment_summary,
        noindex=total < 3,
        segment_jsonld=json.dumps(segment_jsonld, ensure_ascii=False).replace("</", "<\\/"),
    )


@app.get("/observatoire/region/{region_slug}", response_class=HTMLResponse)
def observatory_region(request: Request, region_slug: str, db: Session = Depends(get_db)):
    region = _resolve_distinct_slug(db, Auction.region, region_slug)
    if not region:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "observatory_segment.html", _observatory_segment(
        request, db, segment_kind="région", segment_label=region,
    ))


@app.get("/observatoire/categorie/{category_slug}", response_class=HTMLResponse)
def observatory_category(request: Request, category_slug: str, db: Session = Depends(get_db)):
    category = _resolve_distinct_slug(db, Auction.category, category_slug)
    if not category:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "observatory_segment.html", _observatory_segment(
        request, db, segment_kind="catégorie", segment_label=category,
    ))


@app.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request, db: Session = Depends(get_db)):
    sources = [source for source in load_sources() if source.get("enabled", False)]
    runs = db.scalars(select(SourceRun).order_by(SourceRun.started_at.desc())).all()
    latest: dict[str, SourceRun] = {}
    for run in runs:
        latest.setdefault(run.source_key, run)
    return templates.TemplateResponse(request, "sources.html", _base_context(
        request, sources=sources, latest_runs=latest,
        canonical=f"{settings.base_url}/sources",
        page_title=f"Sources et transparence — {settings.site_name}",
    ))


@app.get("/kit-partenaires", response_class=HTMLResponse)
def partner_kit(request: Request):
    badge_html = (
        '<a href="https://encheresradar.fr" aria-label="Découvrir les ventes sur Enchères Radar">\n'
        '  <img src="https://encheresradar.fr/static/badges/vu-sur-encheres-radar.svg" '
        'alt="Vu sur Enchères Radar" width="240" height="64">\n</a>'
    )
    return templates.TemplateResponse(request, "partner_kit.html", _base_context(
        request, badge_html=badge_html,
        canonical=f"{settings.base_url}/kit-partenaires",
        page_title=f"Badge partenaire Vu sur Enchères Radar — {settings.site_name}",
        meta_description="Badge HTML simple pour les organisateurs dont les ventes sont référencées par Enchères Radar.",
        noindex=True,
    ))


@app.api_route("/proposer-une-vente", methods=["GET", "POST"], response_class=HTMLResponse)
async def propose_auction(request: Request, db: Session = Depends(get_db)):
    values: dict[str, str] = {}
    errors: list[str] = []
    submitted = False
    response_status = 400
    if request.method == "POST":
        origin = request.headers.get("origin", "").rstrip("/")
        if origin and origin != settings.base_url:
            raise HTTPException(403, "Origine du formulaire refusée")
        body = await request.body()
        if len(body) > 20_000:
            raise HTTPException(413, "Formulaire trop volumineux")
        parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        values = {key: items[0].strip() for key, items in parsed.items()}
        if values.get("website"):
            submitted = True
        else:
            if not _valid_form_token(values.get("form_token", ""), "propose-auction"):
                errors.append("Le formulaire a expiré. Rechargez la page puis recommencez.")
            required = {
                "organizer": "Organisateur",
                "contact_name": "Nom du contact",
                "contact_email": "Courriel",
                "title": "Titre de la vente",
                "start_at_text": "Date de la vente",
                "city": "Ville",
                "category": "Catégorie",
                "auction_type": "Format",
                "source_url": "Lien officiel",
            }
            for key, label in required.items():
                if not values.get(key):
                    errors.append(f"{label} : champ obligatoire.")
            if values.get("contact_email") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", values["contact_email"]):
                errors.append("Courriel : adresse invalide.")
            if values.get("auction_type") not in MODE_LABELS:
                errors.append("Format : valeur invalide.")
            source = urlparse(values.get("source_url", ""))
            if source.scheme not in {"http", "https"} or not source.netloc:
                errors.append("Lien officiel : adresse web invalide.")
            if values.get("accept_rules") != "yes":
                errors.append("Vous devez confirmer que le lien est officiel et que les informations sont exactes.")
            limits = {
                "organizer": 240, "contact_name": 240, "contact_email": 320,
                "title": 500, "start_at_text": 80, "city": 160,
                "category": 120, "auction_type": 24, "source_url": 1500,
            }
            if any(len(values.get(key, "")) > limit for key, limit in limits.items()):
                errors.append("Un champ est trop long.")
            if not errors and _email_rate_limited(db, AuctionSubmission, values["contact_email"]):
                errors.append("Trop d’envois récents. Réessayez dans une heure.")
                response_status = 429
            if not errors:
                duplicate = db.scalar(select(AuctionSubmission.id).where(
                    AuctionSubmission.source_url == values["source_url"],
                    AuctionSubmission.created_at >= utcnow() - timedelta(days=1),
                ).limit(1))
                if not duplicate:
                    db.add(AuctionSubmission(
                        organizer=values["organizer"], contact_name=values["contact_name"],
                        contact_email=values["contact_email"].lower(), title=values["title"],
                        start_at_text=values["start_at_text"], city=values["city"],
                        category=values["category"], auction_type=values["auction_type"],
                        source_url=values["source_url"], status="pending", created_at=utcnow(),
                    ))
                    db.commit()
                submitted = True
                values = {}
    return templates.TemplateResponse(request, "submit_auction.html", _base_context(
        request, values=values, errors=errors, submitted=submitted,
        form_token=_make_form_token("propose-auction"),
        canonical=f"{settings.base_url}/proposer-une-vente",
        page_title=f"Proposer une vente gratuitement — {settings.site_name}",
    ), status_code=response_status if errors else 200)


@app.get("/administration", response_class=HTMLResponse)
def administration_page(request: Request):
    if not _admin_token_is_configured():
        raise HTTPException(503, "Administration indisponible tant que le jeton n’est pas configuré")
    return templates.TemplateResponse(request, "administration.html", _base_context(
        request,
        canonical=f"{settings.base_url}/administration",
        page_title=f"Administration — {settings.site_name}",
        noindex=True,
    ))


@app.api_route("/signaler-une-vente", methods=["GET", "POST"], response_class=HTMLResponse)
async def report_auction(request: Request, db: Session = Depends(get_db)):
    values: dict[str, str] = {}
    errors: list[str] = []
    submitted = False
    response_status = 400
    if request.method == "POST":
        origin = request.headers.get("origin", "").rstrip("/")
        if origin and origin != settings.base_url:
            raise HTTPException(403, "Origine du formulaire refusée")
        body = await request.body()
        if len(body) > 20_000:
            raise HTTPException(413, "Formulaire trop volumineux")
        parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        values = {key: items[0].strip() for key, items in parsed.items()}
        if values.get("website"):
            submitted = True
            values = {}
            return templates.TemplateResponse(request, "report_auction.html", _base_context(
                request, values=values, errors=errors, submitted=submitted,
                form_token=_make_form_token("report-auction"),
                canonical=f"{settings.base_url}/signaler-une-vente",
                page_title=f"Corriger ou retirer une vente — {settings.site_name}",
            ))
        if not _valid_form_token(values.get("form_token", ""), "report-auction"):
            errors.append("Le formulaire a expiré. Rechargez la page puis recommencez.")
        request_type = values.get("request_type", "")
        auction_url = values.get("auction_url", "")
        contact_email = values.get("contact_email", "")
        details = values.get("details", "")
        if request_type not in {"correction", "removal"}:
            errors.append("Choisissez correction ou retrait.")
        parsed_url = urlparse(auction_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            errors.append("Indiquez le lien de la vente concernée.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact_email):
            errors.append("Indiquez une adresse courriel valide.")
        if len(details) < 10:
            errors.append("Expliquez la demande en quelques mots.")
        if len(contact_email) > 320 or len(auction_url) > 1500 or len(details) > 4000:
            errors.append("Un champ est trop long.")
        if values.get("accept_rules") != "yes":
            errors.append("Confirmez l'exactitude de la demande.")
        if not errors and _email_rate_limited(db, CorrectionRequest, contact_email):
            errors.append("Trop d’envois récents. Réessayez dans une heure.")
            response_status = 429
        if not errors:
            duplicate = db.scalar(select(CorrectionRequest.id).where(
                CorrectionRequest.request_type == request_type,
                CorrectionRequest.auction_url == auction_url,
                func.lower(CorrectionRequest.contact_email) == contact_email.lower(),
                CorrectionRequest.created_at >= utcnow() - timedelta(days=1),
            ).limit(1))
            if not duplicate:
                db.add(CorrectionRequest(
                    request_type=request_type, auction_url=auction_url,
                    contact_email=contact_email.lower(), details=details[:4000],
                    status="pending", created_at=utcnow(),
                ))
                db.commit()
            submitted = True
    return templates.TemplateResponse(request, "report_auction.html", _base_context(
        request, values=values, errors=errors, submitted=submitted,
        form_token=_make_form_token("report-auction"),
        canonical=f"{settings.base_url}/signaler-une-vente",
        page_title=f"Corriger ou retirer une vente — {settings.site_name}",
    ), status_code=response_status if errors else 200)


@app.get("/guides", response_class=HTMLResponse)
def guides_index(request: Request):
    canonical = f"{settings.base_url}/guides"
    collection_jsonld = {
        "@context": "https://schema.org", "@type": "CollectionPage",
        "name": "Guides pratiques des ventes aux enchères", "url": canonical,
        "description": "Conseils pratiques pour préparer une enchère, comprendre les frais et vérifier une vente.",
        "mainEntity": {
            "@type": "ItemList", "numberOfItems": len(GUIDES),
            "itemListElement": [
                {"@type": "ListItem", "position": position, "name": guide["title"], "url": f"{canonical}/{slug}"}
                for position, (slug, guide) in enumerate(GUIDES.items(), start=1)
            ],
        },
    }
    return templates.TemplateResponse(request, "guides_index.html", _base_context(
        request, guides=GUIDES, canonical=canonical,
        meta_description="Guides pratiques pour acheter aux enchères, calculer les frais, enchérir en ligne et préparer le retrait d’un bien.",
        page_title=f"Guides pratiques des ventes aux enchères — {settings.site_name}",
        collection_jsonld=json.dumps(collection_jsonld, ensure_ascii=False).replace("</", "<\\/"),
    ))


@app.api_route("/alertes-email", methods=["GET", "POST"], response_class=HTMLResponse)
async def email_alerts_page(request: Request, db: Session = Depends(get_db)):
    available = email_alerts_configured()
    values: dict[str, str] = {}
    errors: list[str] = []
    submitted = False
    categories = db.scalars(select(Auction.category).where(
        Auction.status.in_(["upcoming", "live"]), Auction.category != "",
    ).distinct().order_by(Auction.category)).all()
    regions = db.scalars(select(Auction.region).where(
        Auction.status.in_(["upcoming", "live"]), Auction.region != "",
    ).distinct().order_by(Auction.region)).all()
    if request.method == "POST":
        if not available:
            errors.append("Les alertes email ne sont pas encore activées.")
        origin = request.headers.get("origin", "").rstrip("/")
        if origin and origin != settings.base_url:
            raise HTTPException(403, "Origine du formulaire refusée")
        body = await request.body()
        if len(body) > 10_000:
            raise HTTPException(413, "Formulaire trop volumineux")
        parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        values = {key: items[0].strip() for key, items in parsed.items()}
        if values.get("website"):
            submitted = True
        else:
            if not _valid_form_token(values.get("form_token", ""), "email-alert"):
                errors.append("Le formulaire a expiré. Rechargez la page.")
            email = values.get("email", "").lower()
            category = values.get("category", "")
            region = values.get("region", "")
            auction_type = values.get("auction_type", "")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 320:
                errors.append("Indiquez une adresse email valide.")
            if category and category not in categories:
                errors.append("Catégorie invalide.")
            if region and region not in regions:
                errors.append("Région invalide.")
            if auction_type not in {"", *MODE_LABELS.keys()}:
                errors.append("Format invalide.")
            if values.get("consent") != "yes":
                errors.append("Votre accord est nécessaire pour envoyer l’alerte.")
            if not errors:
                confirmation_token = new_token()
                unsubscribe_token = new_token()
                subscription = db.scalar(select(EmailAlertSubscription).where(
                    func.lower(EmailAlertSubscription.email) == email,
                    EmailAlertSubscription.category == category,
                    EmailAlertSubscription.region == region,
                    EmailAlertSubscription.auction_type == auction_type,
                ))
                if subscription is None:
                    subscription = EmailAlertSubscription(
                        email=email, category=category, region=region, auction_type=auction_type,
                        status="pending", created_at=utcnow(),
                        confirmation_token_hash=token_hash(confirmation_token),
                        unsubscribe_token_hash=token_hash(unsubscribe_token),
                    )
                    db.add(subscription)
                elif subscription.status == "active":
                    errors.append("Cette alerte est déjà active.")
                else:
                    subscription.confirmation_token_hash = token_hash(confirmation_token)
                    subscription.unsubscribe_token_hash = token_hash(unsubscribe_token)
                if not errors:
                    labels = [category or "toutes les catégories", region or "toute la France", MODE_LABELS.get(auction_type, "tous les formats")]
                    try:
                        send_confirmation_email(email, confirmation_token, " · ".join(labels))
                    except Exception:
                        errors.append("L’email de confirmation n’a pas pu être envoyé. Réessayez plus tard.")
                    else:
                        db.commit()
                        submitted = True
                        values = {}
    return templates.TemplateResponse(request, "email_alerts.html", _base_context(
        request, available=available, values=values, errors=errors, submitted=submitted,
        categories=categories, regions=regions, form_token=_make_form_token("email-alert"),
        canonical=f"{settings.base_url}/alertes-email",
        page_title=f"Alertes email des ventes aux enchères — {settings.site_name}",
        meta_description="Recevez une fois par semaine les ventes correspondant à une catégorie, une région et un format.",
    ), status_code=400 if errors else 200)


@app.get("/alertes-email/confirmer", response_class=HTMLResponse)
def confirm_email_alert(request: Request, token: str = Query("", max_length=200), db: Session = Depends(get_db)):
    subscription = db.scalar(select(EmailAlertSubscription).where(
        EmailAlertSubscription.confirmation_token_hash == token_hash(token),
        EmailAlertSubscription.status == "pending",
    )) if token else None
    if subscription:
        subscription.status = "active"
        subscription.confirmed_at = utcnow()
        subscription.confirmation_token_hash = ""
        db.commit()
    return templates.TemplateResponse(request, "email_alert_status.html", _base_context(
        request, success=bool(subscription), action="confirmation", noindex=True,
        page_title=f"Confirmation de l’alerte — {settings.site_name}",
    ))


@app.get("/alertes-email/desabonner", response_class=HTMLResponse)
def unsubscribe_email_alert(request: Request, token: str = Query("", max_length=200), db: Session = Depends(get_db)):
    subscription = db.scalar(select(EmailAlertSubscription).where(
        EmailAlertSubscription.unsubscribe_token_hash == token_hash(token),
    )) if token else None
    if subscription:
        db.delete(subscription)
        db.commit()
    return templates.TemplateResponse(request, "email_alert_status.html", _base_context(
        request, success=bool(subscription), action="unsubscribe", noindex=True,
        page_title=f"Désabonnement de l’alerte — {settings.site_name}",
    ))


@app.get("/guides/{guide_slug}", response_class=HTMLResponse)
def guide_page(request: Request, guide_slug: str):
    guide = GUIDES.get(guide_slug)
    if not guide:
        raise HTTPException(404)
    canonical = f"{settings.base_url}/guides/{guide_slug}"
    article_jsonld = {
        "@context": "https://schema.org", "@type": "Article",
        "headline": guide["title"], "description": guide["description"],
        "dateModified": guide["updated_iso"], "mainEntityOfPage": canonical,
        "author": {"@type": "Organization", "name": settings.site_name},
        "publisher": {"@type": "Organization", "name": settings.site_name},
    }
    faq = GUIDE_FAQS.get(guide_slug, [])
    structured_data: list[dict] = [article_jsonld]
    if faq:
        structured_data.append({
            "@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": question, "acceptedAnswer": {"@type": "Answer", "text": answer}}
                for question, answer in faq
            ],
        })
    return templates.TemplateResponse(request, "guide.html", _base_context(
        request, guide=guide, guide_slug=guide_slug, guides=GUIDES, faq=faq,
        article_jsonld=json.dumps(structured_data, ensure_ascii=False).replace("</", "<\\/"),
        canonical=canonical, meta_description=guide["description"],
        page_title=f"{guide.get('seo_title', guide['title'])} — {settings.site_name}",
    ))


@app.get("/outils/calculateur-cout", response_class=HTMLResponse)
def cost_calculator(request: Request):
    canonical = f"{settings.base_url}/outils/calculateur-cout"
    calculator_jsonld = {
        "@context": "https://schema.org", "@type": "WebApplication",
        "name": "Calculateur du coût total d’une enchère",
        "description": "Estimer le coût total d’un achat aux enchères et calculer une enchère maximale selon un budget.",
        "url": canonical, "applicationCategory": "FinanceApplication",
        "operatingSystem": "Navigateur web", "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
    }
    return templates.TemplateResponse(request, "cost_calculator.html", _base_context(
        request, canonical=canonical,
        meta_description="Calculez gratuitement le coût total d’une enchère : prix d’adjudication, frais acheteur, transport, stockage et remise en état.",
        page_title=f"Calculateur du coût total d’une enchère — {settings.site_name}",
        calculator_jsonld=json.dumps(calculator_jsonld, ensure_ascii=False).replace("</", "<\\/"),
    ))


LEGAL_PAGES = {
    "mentions-legales": ("Mentions légales", "legal_mentions.html"),
    "cookies": ("Gestion des cookies", "cookies.html"),
}

LEGAL_META_DESCRIPTIONS = {
    "mentions-legales": "Mentions légales et informations relatives à l’éditeur du site Enchères Radar.",
    "confidentialite": "Politique de confidentialité d’Enchères Radar et informations sur le traitement des données.",
    "cookies": "Cookies et stockages locaux utilisés par Enchères Radar, leur finalité et les moyens de les gérer.",
}


@app.get("/mentions-legales", response_class=HTMLResponse)
@app.get("/cookies", response_class=HTMLResponse)
def legal_page(request: Request):
    legal_slug = request.url.path.lstrip("/")
    title, template = LEGAL_PAGES[legal_slug]
    return templates.TemplateResponse(request, template, _base_context(
        request, canonical=f"{settings.base_url}/{legal_slug}",
        page_title=f"{title} — {settings.site_name}", title=title,
        meta_description=LEGAL_META_DESCRIPTIONS[legal_slug],
    ))


@app.api_route("/confidentialite", methods=["GET", "POST"], response_class=HTMLResponse)
async def privacy_page(request: Request, db: Session = Depends(get_db)):
    values: dict[str, str] = {}
    errors: list[str] = []
    submitted = False
    response_status = 400
    if request.method == "POST":
        origin = request.headers.get("origin", "").rstrip("/")
        if origin and origin != settings.base_url:
            raise HTTPException(403, "Origine du formulaire refusée")
        body = await request.body()
        if len(body) > 20_000:
            raise HTTPException(413, "Formulaire trop volumineux")
        parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        values = {key: items[0].strip() for key, items in parsed.items()}
        if values.get("website"):
            submitted = True
            values = {}
        else:
            if not _valid_form_token(values.get("form_token", ""), "privacy-request"):
                errors.append("Le formulaire a expiré. Rechargez la page puis recommencez.")
            request_type = values.get("request_type", "")
            contact_email = values.get("contact_email", "")
            details = values.get("details", "")
            allowed_types = {"access", "rectification", "deletion", "restriction", "opposition", "other"}
            if request_type not in allowed_types:
                errors.append("Choisissez le type de demande.")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact_email):
                errors.append("Indiquez une adresse courriel valide.")
            if len(details) < 10:
                errors.append("Décrivez votre demande en quelques mots.")
            if len(contact_email) > 320 or len(details) > 4000:
                errors.append("Un champ est trop long.")
            if values.get("privacy_notice") != "yes":
                errors.append("Confirmez avoir lu les informations sur ce formulaire.")
            if not errors and _email_rate_limited(db, PrivacyRequest, contact_email):
                errors.append("Trop d’envois récents. Réessayez dans une heure.")
                response_status = 429
            if not errors:
                db.add(PrivacyRequest(
                    request_type=request_type, contact_email=contact_email.lower(),
                    details=details[:4000], status="pending", created_at=utcnow(),
                ))
                db.commit()
                submitted = True
                values = {}
    return templates.TemplateResponse(request, "privacy.html", _base_context(
        request, values=values, errors=errors, submitted=submitted,
        form_token=_make_form_token("privacy-request"),
        canonical=f"{settings.base_url}/confidentialite",
        page_title=f"Politique de confidentialité — {settings.site_name}",
        meta_description=LEGAL_META_DESCRIPTIONS["confidentialite"],
    ), status_code=response_status if errors else 200)


def _auction_public(auction: Auction) -> dict:
    return {
        "id": auction.id,
        "title": auction.title,
        "type": auction.auction_type,
        "category": auction.category,
        "status": auction.status,
        "start_at": structured_date(auction.start_at, auction.start_time_known),
        "end_at": structured_date(auction.end_at, auction.end_time_known) if auction.end_at and not auction.end_is_estimated else None,
        "start_time_known": auction.start_time_known,
        "date_role": auction.date_role,
        "house_name": auction.house_name,
        "city": auction.city,
        "region": auction.region,
        "url": f"{settings.base_url}/encheres/{auction.id}/{auction.slug}",
        "sources": [{"name": listing.source_name, "url": listing.source_url} for listing in auction.listings if listing.is_active],
    }


@app.get("/api/auctions")
def api_auctions(
    q: str = "", type: str = "", category: str = "", region: str = "",
    city: str = "", date: str = "", day: str = "", horizon: str = "",
    near: str = Query("", max_length=120), radius: str = "50",
    limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
):
    conditions = _conditions(q, type, category, region, date, "active", city, day, horizon,
                             near=near.strip(), radius=radius, db=db)
    stmt = select(Auction).options(selectinload(Auction.listings)).where(*conditions).order_by(Auction.start_at.asc()).limit(limit)
    auctions = db.scalars(stmt).unique().all()
    return {"count": len(auctions), "items": [_auction_public(auction) for auction in auctions]}


@app.get("/favoris", response_class=HTMLResponse)
def favorites_page(request: Request):
    return templates.TemplateResponse(request, "favorites.html", _base_context(
        request, page_title="Vos ventes favorites", noindex=True,
        meta_description="Vos ventes enregistrées sur cet appareil, toutes pages confondues.",
    ), headers={"Cache-Control": "private, no-store"})


@app.post("/api/favorites")
def favorite_sales(request: Request, ids: list[int] = Body(..., max_length=100), db: Session = Depends(get_db)):
    if any(value <= 0 or value > 2147483647 for value in ids):
        raise HTTPException(422, "Identifiants de ventes invalides.")
    auctions = db.scalars(select(Auction).options(selectinload(Auction.listings)).where(
        Auction.id.in_(set(ids)), Auction.status.in_(["upcoming", "live"]),
        Auction.listings.any(AuctionListing.is_active.is_(True)),
    ).order_by(Auction.start_at.asc(), Auction.id.asc())).unique().all()
    context = _base_context(request)
    card = templates.env.get_template("partials/auction_card.html")
    # Read only: IDs are not stored and are not part of the request URL.
    return JSONResponse({"items": [
        {"id": sale.id, "date": ensure_utc(sale.start_at).isoformat(),
         "html": card.render(**context, auction=sale)} for sale in auctions
    ]}, headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})


@app.post("/api/cities/nearest")
def nearest_city(latitude: float = Body(..., ge=-90, le=90), longitude: float = Body(..., ge=-180, le=180)):
    # Coordinates are used only in memory; no persistence or external geocoder.
    place = min(communes(), key=lambda row: distance_km(latitude, longitude, row["lat"], row["lon"]))
    if distance_km(latitude, longitude, place["lat"], place["lon"]) > 30:
        raise HTTPException(404, "Aucune commune proche trouvée. Saisissez une ville française.")
    return {"label": place["label"]}


@app.get("/api/cities")
def city_suggestions(q: str = Query("", max_length=120)):
    return {"items": [{"label": row["label"]} for row in search_places(q)]}


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    last_run = db.scalar(select(SourceRun).order_by(SourceRun.started_at.desc()).limit(1))
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    return {
        "status": "ok",
        "auctions": int(db.scalar(select(func.count(Auction.id))) or 0),
        "active_auctions": int(db.scalar(select(func.count(Auction.id)).where(
            Auction.status.in_(["upcoming", "live"]), active_listing,
        )) or 0),
        "last_ingestion_at": last_run.started_at.isoformat() if last_run else None,
        "last_ingestion_status": last_run.status if last_run else None,
        "time": utcnow().isoformat(),
    }


def _verify_admin(authorization: str | None) -> None:
    if not _admin_token_is_configured():
        raise HTTPException(503, "ADMIN_TOKEN doit contenir au moins 24 caractères avant utilisation")
    expected = f"Bearer {settings.admin_token}"
    if not authorization or not secrets.compare_digest(authorization, expected):
        raise HTTPException(401, "Jeton administrateur invalide")


SOURCE_HEALTH_LABELS = {
    "healthy": "Opérationnelle",
    "empty": "Aucun résultat",
    "running": "Collecte en cours",
    "stale": "En retard",
    "error": "Erreur",
    "never": "Jamais lancée",
    "disabled": "Désactivée",
}


def _source_health(source: dict, run: SourceRun | None, now) -> tuple[str, int | None, int | None]:
    if not source.get("enabled", False):
        return "disabled", None, None
    if run is None:
        return "never", None, None
    started_at = ensure_utc(run.started_at)
    age_minutes = max(0, int((now - started_at).total_seconds() // 60))
    duration_seconds = None
    if run.finished_at:
        duration_seconds = max(0, int((ensure_utc(run.finished_at) - started_at).total_seconds()))
    if run.status == "error":
        return "error", age_minutes, duration_seconds
    if run.status == "running":
        stuck_after = max(settings.ingest_interval_minutes * 2, 120)
        return ("stale" if age_minutes > stuck_after else "running"), age_minutes, duration_seconds
    stale_after = max(settings.ingest_interval_minutes * 3, 180)
    if age_minutes > stale_after:
        return "stale", age_minutes, duration_seconds
    if run.status == "success" and run.fetched_count == 0:
        return "empty", age_minutes, duration_seconds
    return "healthy", age_minutes, duration_seconds


@app.post("/api/admin/ingest")
def admin_ingest(source: str | None = None, authorization: str | None = Header(None)):
    _verify_admin(authorization)
    if source:
        enabled_keys = {item.get("key") for item in load_sources() if item.get("enabled", False)}
        if source not in enabled_keys:
            raise HTTPException(404, "Source active introuvable")
    try:
        return {"results": run_all_sources(source)}
    except IngestionBusyError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/admin/runs")
def admin_runs(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    runs = db.scalars(select(SourceRun).order_by(SourceRun.started_at.desc()).limit(100)).all()
    return {"items": [{
        "source": run.source_key, "status": run.status, "started_at": ensure_utc(run.started_at).isoformat(),
        "finished_at": ensure_utc(run.finished_at).isoformat() if run.finished_at else None,
        "fetched": run.fetched_count, "inserted": run.inserted_count,
        "updated": run.updated_count, "error": run.error_message,
    } for run in runs]}


@app.get("/api/admin/system-health")
def admin_system_health(authorization: str | None = Header(None)):
    _verify_admin(authorization)
    try:
        payload = json.loads(settings.monitor_status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {
            "status": "unknown",
            "checked_at": None,
            "checks": [{
                "key": "monitor", "label": "Surveillance", "status": "unknown",
                "message": "Aucun contrôle enregistré pour le moment.",
            }],
        }
    checks = []
    for item in payload.get("checks", [])[:10]:
        status = item.get("status") if item.get("status") in {"ok", "error", "unknown"} else "unknown"
        checks.append({
            "key": str(item.get("key", "check"))[:40],
            "label": str(item.get("label", "Contrôle"))[:80],
            "status": status,
            "message": str(item.get("message", ""))[:300],
        })
    checked_at = parse_datetime(str(payload.get("checked_at", "")))
    if not checked_at or utcnow() - ensure_utc(checked_at) > timedelta(minutes=15):
        checks.append({
            "key": "monitor", "label": "Surveillance", "status": "error",
            "message": "Le contrôle automatique ne s’est pas exécuté récemment.",
        })
    overall = "ok" if checks and all(item["status"] == "ok" for item in checks) else "error"
    return {
        "status": overall,
        "checked_at": ensure_utc(checked_at).isoformat() if checked_at else None,
        "checks": checks,
    }


@app.get("/api/admin/sources")
def admin_sources(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    runs = db.scalars(select(SourceRun).order_by(SourceRun.started_at.desc())).all()
    latest: dict[str, SourceRun] = {}
    runs_by_source: dict[str, list[SourceRun]] = {}
    for run in runs:
        latest.setdefault(run.source_key, run)
        runs_by_source.setdefault(run.source_key, []).append(run)
    active_listing_counts = dict(db.execute(
        select(AuctionListing.source_key, func.count(AuctionListing.id))
        .where(AuctionListing.is_active.is_(True))
        .group_by(AuctionListing.source_key)
    ).all())
    validation_issues = db.scalars(select(SourceValidationIssue).where(
        SourceValidationIssue.is_active.is_(True)
    ).order_by(SourceValidationIssue.last_seen_at.desc()).limit(100)).all()
    validation_issue_counts = Counter(issue.source_key for issue in validation_issues)
    now = utcnow()
    items = []
    alerts = []
    for issue in validation_issues:
        alerts.append({
            "id": f"validation:{issue.fingerprint}",
            "source_key": issue.source_key,
            "source_name": issue.source_name,
            "severity": "critical" if issue.severity == "block" else "warning",
            "title": ("Dates à vérifier" if issue.code in {"invalid_date_range", "date_conflict"}
                      else "Lien source bloqué" if issue.severity == "block" else "Lien source à contrôler"),
            "message": issue.message,
            "last_error": "",
            "source_url": issue.source_url,
            "external_id": issue.external_id,
            "detected_at": ensure_utc(issue.last_seen_at).isoformat(),
        })
    for source in load_sources():
        run = latest.get(source.get("key", ""))
        health_status, age_minutes, duration_seconds = _source_health(source, run, now)
        consecutive_errors = 0
        for previous_run in runs_by_source.get(source.get("key", ""), []):
            if previous_run.status != "error":
                break
            consecutive_errors += 1
        if source.get("enabled", False) and consecutive_errors >= settings.source_alert_failure_threshold:
            alerts.append({
                "id": f"repeated-error:{source.get('key', '')}",
                "source_key": source.get("key"),
                "source_name": source.get("name"),
                "severity": "critical",
                "title": "Échecs répétés",
                "message": f"{consecutive_errors} collectes consécutives ont échoué.",
                "last_error": run.error_message if run else "",
                "detected_at": ensure_utc(run.started_at).isoformat() if run else now.isoformat(),
            })
        elif source.get("enabled", False) and health_status == "stale":
            alerts.append({
                "id": f"stale:{source.get('key', '')}",
                "source_key": source.get("key"),
                "source_name": source.get("name"),
                "severity": "warning",
                "title": "Collecte en retard",
                "message": f"Aucun passage récent depuis {age_minutes or 0} minutes.",
                "last_error": "",
                "detected_at": ensure_utc(run.started_at).isoformat() if run else now.isoformat(),
            })
        items.append({
            "key": source.get("key"),
            "name": source.get("name"),
            "connector": source.get("connector"),
            "enabled": bool(source.get("enabled", False)),
            "rights_basis": source.get("rights_basis"),
            "commercial_use_status": source.get("commercial_use_status", "unknown"),
            "note": source.get("note", ""),
            "health_status": health_status,
            "health_label": SOURCE_HEALTH_LABELS[health_status],
            "last_status": run.status if run else None,
            "last_run_at": ensure_utc(run.started_at).isoformat() if run else None,
            "last_finished_at": ensure_utc(run.finished_at).isoformat() if run and run.finished_at else None,
            "age_minutes": age_minutes,
            "duration_seconds": duration_seconds,
            "fetched": run.fetched_count if run else 0,
            "inserted": run.inserted_count if run else 0,
            "updated": run.updated_count if run else 0,
            "active_listings": int(active_listing_counts.get(source.get("key", ""), 0)),
            "validation_issues": int(validation_issue_counts.get(source.get("key", ""), 0)),
            "last_error": run.error_message if run and run.status == "error" else "",
            "consecutive_errors": consecutive_errors,
        })
    order = {"error": 0, "stale": 1, "never": 2, "running": 3, "empty": 4, "healthy": 5, "disabled": 6}
    items.sort(key=lambda item: (order[item["health_status"]], item["name"] or item["key"]))
    summary = {key: 0 for key in SOURCE_HEALTH_LABELS}
    for item in items:
        summary[item["health_status"]] += 1
    summary["total"] = len(items)
    summary["active"] = sum(1 for item in items if item["enabled"])
    summary["attention"] = summary["error"] + summary["stale"] + summary["never"]
    summary["alerts"] = len(alerts)
    email_configured = bool(settings.smtp_host and settings.alert_email_to and settings.alert_email_from)
    return {
        "summary": summary,
        "email_alerts": {
            "enabled": settings.alert_email_enabled,
            "configured": email_configured,
            "status": "active" if settings.alert_email_enabled and email_configured else "not_configured",
        },
        "alerts": sorted(alerts, key=lambda alert: (alert["severity"] != "critical", alert["source_name"] or "")),
        "items": items,
    }


@app.get("/api/admin/submissions")
def admin_submissions(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    submissions = db.scalars(
        select(AuctionSubmission).order_by(AuctionSubmission.created_at.desc()).limit(100)
    ).all()
    published = {
        external_id: (auction_id, auction_slug)
        for external_id, auction_id, auction_slug in db.execute(
            select(AuctionListing.external_id, Auction.id, Auction.slug)
            .join(Auction, Auction.id == AuctionListing.auction_id)
            .where(AuctionListing.source_key == "manual-submissions")
        ).all()
    }
    return {"items": [{
        "id": item.id, "organizer": item.organizer, "contact_name": item.contact_name,
        "contact_email": item.contact_email, "title": item.title,
        "start_at": item.start_at_text, "city": item.city, "category": item.category,
        "type": item.auction_type, "source_url": item.source_url,
        "status": item.status, "created_at": ensure_utc(item.created_at).isoformat(),
        "published_url": (
            f"{settings.base_url}/encheres/{published[str(item.id)][0]}/{published[str(item.id)][1]}"
            if str(item.id) in published else None
        ),
    } for item in submissions]}


@app.post("/api/admin/submissions/{submission_id}/status")
def admin_submission_status(
    submission_id: int,
    status: str = Query(...),
    authorization: str | None = Header(None),
    db: Session = Depends(get_db),
):
    _verify_admin(authorization)
    if status not in {"approved", "rejected"}:
        raise HTTPException(400, "Statut de proposition invalide")
    submission = db.get(AuctionSubmission, submission_id)
    if not submission:
        raise HTTPException(404, "Proposition introuvable")
    if submission.status != "pending":
        raise HTTPException(409, "Cette proposition a déjà été traitée")

    published_url = None
    if status == "approved":
        start_at = parse_datetime(submission.start_at_text)
        if not start_at:
            raise HTTPException(400, "Date de vente invalide")
        if start_at < utcnow() - timedelta(hours=6):
            raise HTTPException(400, "Cette vente est déjà terminée")
        payload = AuctionPayload(
            source_key="manual-submissions",
            source_name="Proposition validée par Enchères Radar",
            external_id=str(submission.id),
            title=submission.title,
            start_at=start_at,
            source_url=submission.source_url,
            auction_type=submission.auction_type,
            category=submission.category,
            house_name=submission.organizer,
            city=submission.city,
        )
        _action, auction = upsert_payload(db, payload, utcnow())
        db.flush()
        published_url = f"{settings.base_url}/encheres/{auction.id}/{auction.slug}"

    submission.status = status
    db.commit()
    return {"id": submission.id, "status": submission.status, "published_url": published_url}


@app.get("/api/admin/corrections")
def admin_corrections(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    items = db.scalars(
        select(CorrectionRequest).order_by(CorrectionRequest.created_at.desc()).limit(100)
    ).all()
    return {"items": [{
        "id": item.id, "type": item.request_type, "auction_url": item.auction_url,
        "contact_email": item.contact_email, "details": item.details,
        "status": item.status, "created_at": ensure_utc(item.created_at).isoformat(),
    } for item in items]}


@app.post("/api/admin/corrections/{correction_id}/status")
def admin_correction_status(
    correction_id: int,
    status: str = Query(...),
    authorization: str | None = Header(None),
    db: Session = Depends(get_db),
):
    _verify_admin(authorization)
    if status not in {"processed", "dismissed"}:
        raise HTTPException(400, "Statut de demande invalide")
    correction = db.get(CorrectionRequest, correction_id)
    if not correction:
        raise HTTPException(404, "Demande introuvable")
    if correction.status != "pending":
        raise HTTPException(409, "Cette demande a déjà été traitée")
    correction.status = status
    db.commit()
    return {"id": correction.id, "status": correction.status}


@app.get("/api/admin/privacy-requests")
def admin_privacy_requests(authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    items = db.scalars(select(PrivacyRequest).order_by(PrivacyRequest.created_at.desc()).limit(100)).all()
    return {"items": [{
        "id": item.id, "type": item.request_type, "contact_email": item.contact_email,
        "details": item.details, "status": item.status,
        "created_at": ensure_utc(item.created_at).isoformat(),
    } for item in items]}


@app.post("/api/admin/privacy-requests/{request_id}/status")
def admin_privacy_request_status(request_id: int, status: str = Query(...), authorization: str | None = Header(None), db: Session = Depends(get_db)):
    _verify_admin(authorization)
    if status not in {"processed", "dismissed"}:
        raise HTTPException(400, "Statut de demande invalide")
    item = db.get(PrivacyRequest, request_id)
    if not item:
        raise HTTPException(404, "Demande introuvable")
    if item.status != "pending":
        raise HTTPException(409, "Cette demande a déjà été traitée")
    item.status = status
    db.commit()
    return {"id": item.id, "status": item.status}


@app.get("/rss.xml")
def rss_feed(q: str = "", category: str = "", region: str = "", type: str = "",
             city: str = "", date: str = "", day: str = "", horizon: str = "",
             near: str = Query("", max_length=120), radius: str = "50", db: Session = Depends(get_db)):
    conditions = _conditions(q, type, category, region, date, "active", city, day, horizon,
                             near=near.strip(), radius=radius, db=db)
    auctions = db.scalars(select(Auction).options(selectinload(Auction.listings)).where(*conditions).order_by(Auction.start_at.asc()).limit(100)).unique().all()
    items = []
    for auction in auctions:
        link = f"{settings.base_url}/encheres/{auction.id}/{auction.slug}"
        items.append(
            "<item>"
            f"<title>{xml_escape(auction.title)}</title>"
            f"<link>{xml_escape(link)}</link>"
            f"<guid isPermaLink=\"true\">{xml_escape(link)}</guid>"
            f"<description>{xml_escape(auction.category)}</description>"
            f"<pubDate>{format_rfc2822(ensure_utc(auction.start_at), usegmt=True)}</pubDate>"
            "</item>"
        )
    title = f"{settings.site_name} — ventes à venir"
    xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<rss version=\"2.0\"><channel>"
        f"<title>{xml_escape(title)}</title><link>{xml_escape(settings.base_url)}</link>"
        f"<description>{xml_escape(settings.site_description)}</description>"
        + "".join(items) + "</channel></rss>"
    )
    return Response(xml, media_type="application/rss+xml; charset=utf-8")


@app.get("/brocantes/rss.xml")
def brocantes_rss(q: str = "", type: str = "", region: str = "", city: str = "", date: str = "", department: str = "", near: str = Query("", max_length=120), radius: str = "50", db: Session = Depends(get_db)):
    conditions = _brocante_conditions(q, type, region, city, date)
    if department:
        catalog = _brocante_local_catalog(db)
        if department not in {slugify(name) for name in departments().values()}:
            raise HTTPException(404)
        conditions.append(BrocanteEvent.id.in_(catalog["departement"].get(department, {}).get("ids", [])))
    if near.strip():
        distances, _error = _brocante_distances(db, near.strip(), radius)
        conditions.append(BrocanteEvent.id.in_(distances))
    events = db.scalars(
        select(BrocanteEvent).where(*conditions)
        .order_by(BrocanteEvent.start_at.asc()).limit(100)
    ).all()
    items = []
    for event in events:
        link = f"{settings.base_url}/brocantes/{event.id}/{event.slug}"
        description = f"{BROCANTE_TYPE_LABELS.get(event.event_type, 'Brocante')} — {event.city or 'Lieu à confirmer'}"
        items.append(
            "<item>" f"<title>{xml_escape(event.title)}</title>"
            f"<link>{xml_escape(link)}</link><guid isPermaLink=\"true\">{xml_escape(link)}</guid>"
            f"<description>{xml_escape(description)}</description>"
            f"<pubDate>{format_rfc2822(ensure_utc(event.start_at), usegmt=True)}</pubDate></item>"
        )
    xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><rss version=\"2.0\"><channel>"
        f"<title>{xml_escape(settings.site_name + ' — brocantes à venir')}</title>"
        f"<link>{xml_escape(settings.base_url + '/brocantes')}</link>"
        "<description>Prochaines brocantes et vide-greniers référencés.</description>"
        + "".join(items) + "</channel></rss>"
    )
    return Response(xml, media_type="application/rss+xml; charset=utf-8")


@app.get("/sitemap.xml")
def sitemap(db: Session = Depends(get_db)):
    urls = [
        ("/", None), ("/observatoire", None), ("/sources", None), ("/brocantes", None),
        ("/villes", None), ("/regions", None),
        ("/proposer-une-vente", None), ("/signaler-une-vente", None), ("/alertes-email", None),
        ("/guides", None), ("/outils/calculateur-cout", None),
    ]
    urls.extend((f"/guides/{slug}", None) for slug in GUIDES)
    for places in published_places(_brocante_local_catalog(db)).values():
        urls.extend((place["url"], None) for place in places)
    urls.extend(
        (f"/observatoire/mois/{snapshot.month}", snapshot.captured_at)
        for snapshot in db.scalars(select(ObservatoryMonthlySnapshot)).all()
    )
    active = Auction.status.in_(["upcoming", "live"])
    active_listing = Auction.listings.any(AuctionListing.is_active.is_(True))
    categories = db.execute(
        select(Auction.category, func.count(Auction.id)).where(active, active_listing, Auction.category != "")
        .group_by(Auction.category).having(func.count(Auction.id) >= 1)
    ).all()
    for category, _count in categories:
        urls.append((f"/categorie/{slugify(category)}", None))
        if _count >= 3:
            urls.append((f"/observatoire/categorie/{slugify(category)}", None))
    regions = db.execute(
        select(Auction.region, func.count(Auction.id)).where(active, active_listing, Auction.region != "")
        .group_by(Auction.region).having(func.count(Auction.id) >= 1)
    ).all()
    for region, _count in regions:
        urls.append((f"/region/{slugify(region)}", None))
        if _count >= 3:
            urls.append((f"/observatoire/region/{slugify(region)}", None))
    city_slugs = set(PERMANENT_AUCTION_CITIES)
    city_slugs.update(slugify(city) for city, count in _directory_counts(db, Auction.city) if count >= 1)
    urls.extend((f"/ville/{slug}", None) for slug in sorted(city_slugs))
    for auction in db.scalars(select(Auction).where(
        active,
        active_listing,
    ).limit(20000)).all():
        urls.append((f"/encheres/{auction.id}/{auction.slug}", auction.updated_at))
    for event in db.scalars(select(BrocanteEvent).where(
        func.coalesce(BrocanteEvent.end_at, BrocanteEvent.start_at) >= utcnow(),
        BrocanteEvent.listings.any(BrocanteListing.is_active.is_(True)),
    ).limit(20000)).all():
        urls.append((f"/brocantes/{event.id}/{event.slug}", event.updated_at))
    entries = []
    seen_paths = set()
    for path, updated in urls:
        if path in seen_paths:
            continue
        seen_paths.add(path)
        lastmod = (
            f"<lastmod>{to_paris(updated).date().isoformat()}</lastmod>"
            if updated else ""
        )
        entries.append(
            f"<url><loc>{xml_escape(settings.base_url + path)}</loc>{lastmod}</url>"
        )
    xml = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">" + "".join(entries) + "</urlset>"
    return Response(xml, media_type="application/xml; charset=utf-8")


@app.get("/robots.txt")
def robots():
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /administration\nDisallow: /api/admin/\nSitemap: {settings.base_url}/sitemap.xml\n")


@app.get("/ads.txt")
def ads_txt():
    value = settings.ads_txt_line.strip()
    if not value or "pub-0000000000000000" in value:
        value = "# Aucune régie publicitaire configurée."
    return PlainTextResponse(value + "\n")


@app.exception_handler(404)
def not_found(request: Request, _exc):
    return templates.TemplateResponse(request, "404.html", _base_context(
        request, page_title=f"Page introuvable — {settings.site_name}", noindex=True,
        missing_brocante=request.url.path.startswith("/brocantes/"),
        missing_auction=request.url.path.startswith("/encheres/"),
    ), status_code=404)

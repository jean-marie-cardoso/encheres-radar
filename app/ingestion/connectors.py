from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Iterable
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from app.config import get_settings
from app.auction_times import has_explicit_time, date_role
from app.ingestion.http_client import RespectfulHttpClient
from app.ingestion.types import AuctionPayload
from app.ingestion.targeted_calendars import idfacto_professional_calendar, arras_judicial_calendar
from app.utils import absolute_url, as_string, clean_html, dotted_get, parse_datetime, slugify, utcnow, to_paris

ALLOWED_RIGHTS_BASES = {
    "demo", "official_api", "official_feed", "permission", "public_metadata", "open_data"
}


def _defaults(source: dict) -> dict:
    return source.get("defaults", {}) if isinstance(source.get("defaults"), dict) else {}


def _auction_type(value: object, default: str = "physical") -> str:
    text = as_string(value).lower()
    has_online = any(word in text for word in ["online", "internet", "live", "virtuel", "en ligne", "chrono"])
    has_physical = any(word in text for word in ["en salle", "sur place", "présentiel", "presentiel"])
    if has_online and has_physical:
        return "hybrid"
    if any(word in text for word in ["hybrid", "hybride", "salle et en ligne", "mixed"]):
        return "hybrid"
    if has_online:
        return "online"
    return default if default in {"online", "physical", "hybrid"} else "physical"


def _safe_int(value: object) -> int | None:
    try:
        return int(str(value).replace(" ", "")) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _end_at_with_default(source: dict, start_at, raw_end: object):
    end_at = parse_datetime(raw_end)
    if end_at is not None:
        return end_at
    configured = source.get("default_duration_hours", _defaults(source).get("default_duration_hours"))
    if configured in (None, ""):
        return None
    try:
        hours = max(1.0, min(720.0, float(configured)))
    except (TypeError, ValueError):
        raise ValueError(f"default_duration_hours invalide pour la source {source.get('key')}")
    return start_at + timedelta(hours=hours)


def _payload_from_mapping(item: dict, source: dict, mapping: dict, base_url: str) -> AuctionPayload | None:
    defaults = _defaults(source)

    def get(field: str, default: object = "") -> object:
        path = mapping.get(field)
        return dotted_get(item, str(path), defaults.get(field, default)) if path else defaults.get(field, default)

    title = as_string(get("title"))
    raw_start_at = get("start_at")
    start_at = parse_datetime(raw_start_at)
    if (
        start_at is not None
        and source.get("assume_future_year")
        and not re.search(r"\b\d{4}\b", as_string(raw_start_at))
        and start_at < utcnow() - timedelta(days=30)
    ):
        try:
            start_at = start_at.replace(year=start_at.year + 1)
        except ValueError:
            start_at = start_at.replace(year=start_at.year + 1, day=28)
    source_url = absolute_url(base_url, as_string(get("source_url")))
    if not title or not start_at or not source_url:
        return None
    return AuctionPayload(
        source_key=source["key"], source_name=source["name"],
        external_id=as_string(get("external_id")), title=title,
        summary=clean_html(as_string(get("summary"))),
        auction_type=_auction_type(get("auction_type"), as_string(defaults.get("auction_type", "physical"))),
        category=as_string(get("category", "Divers")) or "Divers",
        start_at=start_at, end_at=_end_at_with_default(source, start_at, get("end_at")),
        start_time_known=has_explicit_time(raw_start_at),
        end_time_known=has_explicit_time(get("end_at")) and not item.get("_date_only_end", False),
        end_is_estimated=parse_datetime(get("end_at")) is None,
        date_role=date_role(title, source.get("date_role", "")),
        house_name=as_string(get("house_name")), venue_name=as_string(get("venue_name")),
        address=as_string(get("address")), postal_code=as_string(get("postal_code")),
        city=as_string(get("city")), region=as_string(get("region")),
        country=as_string(get("country", "France")) or "France",
        latitude=as_string(get("latitude")) or None, longitude=as_string(get("longitude")) or None,
        image_url=absolute_url(base_url, as_string(get("image_url"))), source_url=source_url,
        catalog_url=absolute_url(base_url, as_string(get("catalog_url"))),
        lots_count=_safe_int(get("lots_count")),
    )


def demo_connector(source: dict) -> list[AuctionPayload]:
    now = utcnow()
    rows = [
        (1, "Véhicules utilitaires et matériels d’atelier", "Véhicules", "hybrid", "Montélimar", "Auvergne-Rhône-Alpes", 86),
        (2, "Mobilier design, luminaires et objets du XXe siècle", "Art et mobilier", "online", "Lyon", "Auvergne-Rhône-Alpes", 214),
        (3, "Matériel informatique professionnel et serveurs", "Informatique", "online", "Paris", "Île-de-France", 143),
        (4, "Bijoux, montres et accessoires de collection", "Bijoux et montres", "hybrid", "Bordeaux", "Nouvelle-Aquitaine", 196),
        (6, "Engins de chantier, outillage et équipements BTP", "Matériel professionnel", "physical", "Avignon", "Provence-Alpes-Côte d’Azur", 72),
        (8, "Vins, spiritueux et grands crus", "Vins", "online", "Dijon", "Bourgogne-Franche-Comté", 318),
        (10, "Liquidation d’un restaurant : cuisine et mobilier", "Liquidations", "physical", "Valence", "Auvergne-Rhône-Alpes", 124),
        (13, "Photographies, tableaux et éditions originales", "Art", "hybrid", "Nantes", "Pays de la Loire", 177),
        (17, "Véhicules particuliers, motos et pièces détachées", "Véhicules", "online", "Marseille", "Provence-Alpes-Côte d’Azur", 231),
        (21, "Machines-outils et stock industriel", "Industrie", "physical", "Lille", "Hauts-de-France", 93),
        (28, "Objets militaires, monnaies et souvenirs historiques", "Collection", "online", "Toulouse", "Occitanie", 205),
        (35, "Immobilier : appartements, maisons et terrains", "Immobilier", "hybrid", "Nîmes", "Occitanie", 18),
    ]
    coordinates = {
        "Montélimar": (44.5588, 4.7509), "Lyon": (45.7640, 4.8357),
        "Paris": (48.8566, 2.3522), "Bordeaux": (44.8378, -0.5792),
        "Avignon": (43.9493, 4.8055), "Dijon": (47.3220, 5.0415),
        "Valence": (44.9334, 4.8924), "Nantes": (47.2184, -1.5536),
        "Marseille": (43.2965, 5.3698), "Lille": (50.6292, 3.0573),
        "Toulouse": (43.6047, 1.4442), "Nîmes": (43.8367, 4.3601),
    }
    result: list[AuctionPayload] = []
    for index, (days, title, category, mode, city, region, lots) in enumerate(rows, start=1):
        start_at = now + timedelta(days=days, hours=(index * 2) % 10)
        latitude, longitude = coordinates[city]
        result.append(AuctionPayload(
            source_key=source["key"], source_name=source["name"], external_id=f"demo-{index}",
            title=title,
            summary="Vente fictive utilisée pour prévisualiser le site. Les informations réelles seront collectées automatiquement par les connecteurs activés.",
            auction_type=mode, category=category, start_at=start_at, end_at=start_at + timedelta(hours=4),
            house_name="Maison de ventes Démonstration", venue_name="Hôtel des ventes",
            city=city, region=region, country="France",
            latitude=str(latitude), longitude=str(longitude),
            source_url=f"https://example.invalid/vente/{index}",
            catalog_url=f"https://example.invalid/vente/{index}/catalogue",
            lots_count=lots, is_demo=True,
        ))
    return result


def rss_connector(source: dict) -> list[AuctionPayload]:
    url = source.get("url") or source.get("feed_url")
    if not url:
        raise ValueError("Le connecteur RSS exige 'url' ou 'feed_url'.")
    defaults = _defaults(source)
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    root = ET.fromstring(response.content)
    items = root.findall(".//item")
    if not items:
        items = [node for node in root.iter() if str(node.tag).rsplit("}", 1)[-1] == "entry"]

    configured_start = source.get("start_fields", ["startDate", "eventDate", "date"])
    start_fields = [str(value) for value in configured_start] if isinstance(configured_start, list) else [str(configured_start)]
    if source.get("use_publication_date_as_start", False):
        start_fields.extend(["pubDate", "published", "updated"])
    configured_end = source.get("end_fields", ["endDate", "eventEnd", "end"])
    end_fields = [str(value) for value in configured_end] if isinstance(configured_end, list) else [str(configured_end)]

    payloads: list[AuctionPayload] = []
    for item in items:
        def text_by_local_name(*names: str) -> str:
            wanted = set(names)
            for node in item.iter():
                local_name = str(node.tag).rsplit("}", 1)[-1]
                if local_name in wanted and node.text and node.text.strip():
                    return node.text.strip()
            return ""

        title = text_by_local_name("title")
        link = text_by_local_name("link")
        if not link:
            for node in item.iter():
                if str(node.tag).rsplit("}", 1)[-1] == "link" and node.attrib.get("href"):
                    link = node.attrib["href"]
                    break
        start_at = parse_datetime(text_by_local_name(*start_fields))
        if title and link and start_at:
            payloads.append(AuctionPayload(
                source_key=source["key"], source_name=source["name"],
                external_id=text_by_local_name("guid", "id"), title=title,
                summary=clean_html(text_by_local_name("description", "summary", "content")),
                auction_type=_auction_type(defaults.get("auction_type", "physical")),
                category=as_string(defaults.get("category", "Divers")) or "Divers",
                start_at=start_at,
                end_at=_end_at_with_default(source, start_at, text_by_local_name(*end_fields)),
                start_time_known=has_explicit_time(text_by_local_name(*start_fields)),
                end_time_known=has_explicit_time(text_by_local_name(*end_fields)),
                end_is_estimated=parse_datetime(text_by_local_name(*end_fields)) is None,
                date_role=date_role(title, source.get("date_role", "")),
                house_name=as_string(defaults.get("house_name", "")),
                city=as_string(defaults.get("city", "")), region=as_string(defaults.get("region", "")),
                country=as_string(defaults.get("country", "France")) or "France",
                source_url=absolute_url(url, link),
            ))
    return payloads


def json_api_connector(source: dict) -> list[AuctionPayload]:
    url, mapping = source.get("url"), source.get("mapping", {})
    if not url or not mapping:
        raise ValueError("Le connecteur JSON API exige 'url' et 'mapping'.")
    max_pages = min(int(source.get("max_pages", 1)), get_settings().max_pages_per_source)
    payloads: list[AuctionPayload] = []
    with RespectfulHttpClient(source) as client:
        for page in range(1, max_pages + 1):
            page_url = url.format(page=page)
            data = client.get(page_url).json()
            items = dotted_get(data, source.get("items_path", ""), data)
            if isinstance(items, dict):
                items = list(items.values())
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if isinstance(item, dict):
                    payload = _payload_from_mapping(item, source, mapping, page_url)
                    if payload:
                        payloads.append(payload)
    return payloads


def csv_connector(source: dict) -> list[AuctionPayload]:
    url, mapping = source.get("url"), source.get("mapping", {})
    if not url or not mapping:
        raise ValueError("Le connecteur CSV exige 'url' et 'mapping'.")
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    encoding = as_string(source.get("encoding")) or response.encoding or "utf-8"
    try:
        body = response.content.decode(encoding)
    except (LookupError, UnicodeDecodeError):
        body = response.content.decode("utf-8-sig", errors="replace")
    delimiter = as_string(source.get("delimiter"))
    if not delimiter:
        try:
            delimiter = csv.Sniffer().sniff(body[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ";"
    max_items = max(1, min(100000, int(source.get("max_items", 10000))))
    payloads: list[AuctionPayload] = []
    reader = csv.DictReader(io.StringIO(body), delimiter=delimiter)
    for index, row in enumerate(reader):
        if index >= max_items:
            break
        payload = _payload_from_mapping(dict(row), source, mapping, str(response.url))
        if payload:
            payloads.append(payload)
    return payloads


def _jsonld_objects(value: object) -> Iterable[dict]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _jsonld_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _jsonld_objects(child)


def _jsonld_event_to_payload(event: dict, source: dict, page_url: str) -> AuctionPayload | None:
    types = event.get("@type") if isinstance(event.get("@type"), list) else [event.get("@type")]
    if not any(as_string(value).lower().endswith("event") for value in types):
        return None
    title, start_at = as_string(event.get("name")), parse_datetime(event.get("startDate"))
    if not title or not start_at:
        return None
    location = event.get("location") if isinstance(event.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    organizer = event.get("organizer") if isinstance(event.get("organizer"), dict) else {}
    offers = event.get("offers") if isinstance(event.get("offers"), dict) else {}
    images = event.get("image")
    image = as_string(images[0] if isinstance(images, list) and images else images)
    mode = event.get("eventAttendanceMode") or _defaults(source).get("auction_type", "physical")
    return AuctionPayload(
        source_key=source["key"], source_name=source["name"],
        external_id=as_string(event.get("@id") or event.get("identifier")), title=title,
        summary=clean_html(as_string(event.get("description"))), auction_type=_auction_type(mode),
        category=as_string(event.get("eventType") or event.get("keywords") or _defaults(source).get("category", "Divers")) or "Divers",
        start_at=start_at, end_at=_end_at_with_default(source, start_at, event.get("endDate")),
        start_time_known=has_explicit_time(event.get("startDate")),
        end_time_known=has_explicit_time(event.get("endDate")),
        end_is_estimated=parse_datetime(event.get("endDate")) is None,
        date_role=date_role(title, source.get("date_role", "start")),
        house_name=as_string(organizer.get("name") or _defaults(source).get("house_name", "")),
        venue_name=as_string(location.get("name")), address=as_string(address.get("streetAddress")),
        postal_code=as_string(address.get("postalCode")), city=as_string(address.get("addressLocality")),
        region=as_string(address.get("addressRegion")),
        country=as_string(address.get("addressCountry") or _defaults(source).get("country", "France")) or "France",
        image_url=absolute_url(page_url, image),
        source_url=absolute_url(page_url, as_string(event.get("url") or offers.get("url") or page_url)),
    )


def _extract_jsonld(html: str, source: dict, page_url: str) -> list[AuctionPayload]:
    soup = BeautifulSoup(html, "html.parser")
    payloads: list[AuctionPayload] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text("", strip=True)
        try:
            data = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            continue
        for obj in _jsonld_objects(data):
            payload = _jsonld_event_to_payload(obj, source, page_url)
            if payload:
                payloads.append(payload)
    return payloads


def jsonld_connector(source: dict) -> list[AuctionPayload]:
    urls = [url for url in (source.get("urls") or [source.get("url")]) if url]
    if not urls:
        raise ValueError("Le connecteur JSON-LD exige 'url' ou 'urls'.")
    payloads: list[AuctionPayload] = []
    with RespectfulHttpClient(source) as client:
        for url in urls[:get_settings().max_pages_per_source]:
            response = client.get(url)
            payloads.extend(_extract_jsonld(response.text, source, str(response.url)))
    return payloads


def sitemap_jsonld_connector(source: dict) -> list[AuctionPayload]:
    sitemap_url = source.get("sitemap_url") or source.get("url")
    if not sitemap_url:
        raise ValueError("Le connecteur sitemap_jsonld exige 'sitemap_url'.")
    max_pages = min(int(source.get("max_pages", get_settings().max_pages_per_source)), get_settings().max_pages_per_source)
    include_pattern = as_string(source.get("include_pattern"))
    payloads: list[AuctionPayload] = []
    with RespectfulHttpClient(source) as client:
        root = ET.fromstring(client.get(sitemap_url).content)
        locations = [node.text.strip() for node in root.findall(".//{*}loc") if node.text]
        for url in [u for u in locations if not include_pattern or include_pattern in u][:max_pages]:
            page = client.get(url)
            payloads.extend(_extract_jsonld(page.text, source, str(page.url)))
    return payloads


def _extract_field(card, spec: object, base_url: str) -> str:
    if isinstance(spec, str):
        node = card.select_one(spec)
        return node.get_text(" ", strip=True) if node else ""
    if not isinstance(spec, dict):
        return ""
    if isinstance(spec.get("parts"), list):
        values = [_extract_field(card, part, base_url) for part in spec["parts"]]
        return str(spec.get("join", " ")).join(value for value in values if value).strip()
    node = card.select_one(spec.get("selector")) if spec.get("selector") else card
    if node is None:
        return ""
    value = node.get_text(" ", strip=True) if spec.get("attr", "text") == "text" else node.get(spec.get("attr"), "")
    if spec.get("regex"):
        match = re.search(str(spec["regex"]), str(value), flags=re.IGNORECASE)
        if not match:
            return ""
        group = int(spec.get("group", 1))
        value = match.group(group)
    if spec.get("slugify"):
        value = slugify(str(value))
    value = f"{spec.get('prefix', '')}{str(value).strip()}{spec.get('suffix', '')}"
    return absolute_url(base_url, value) if spec.get("absolute_url") else value


_FRENCH_MONTH_PATTERN = (
    r"janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|"
    r"septembre|octobre|novembre|décembre|decembre"
)


def _french_date_variants(raw_value: object, mode: str) -> list[tuple[str, str]]:
    """Déplie une liste de dates ou une plage française sans inventer d'heure."""
    value = re.sub(r"\s+", " ", as_string(raw_value).replace("\xa0", " ")).strip()
    if not value:
        return []
    pattern = re.compile(
        rf"(?<!\d)(?P<day1>\d{{1,2}})(?:er)?\s+"
        rf"(?:(?P<month1>{_FRENCH_MONTH_PATTERN})\s+(?:(?P<year1>\d{{4}})\s+)?)?"
        rf"(?P<join>et|au)\s+(?P<day2>\d{{1,2}})(?:er)?\s+"
        rf"(?P<month>{_FRENCH_MONTH_PATTERN})\s+(?P<year>\d{{4}})\b",
        flags=re.IGNORECASE,
    )
    match = pattern.search(value)
    if not match:
        return [(value, "")]
    month = match["month1"] or match["month"]
    year = int(match["year1"] or match["year"])
    first = f"{match['day1']} {month} {year}"
    second = f"{match['day2']} {match['month']} {match['year']}"
    start, end = parse_datetime(first), parse_datetime(second)
    if not start or not end:
        raise ValueError(f"Date de vente invalide : {value}")
    # « 30 décembre au 2 janvier 2027 » commence en 2026.
    if not match["year1"] and to_paris(start).month > to_paris(end).month:
        first = f"{match['day1']} {month} {year - 1}"
        start = parse_datetime(first)
    # La validation isole une période inversée sans bloquer les autres ventes.
    if not start:
        raise ValueError(f"Date de vente invalide : {value}")
    if mode == "french_list" or match.group("join").lower() == "et":
        return [(first, ""), (second, "")]
    return [(first, f"{second} 23:59")]


def _html_item_variants(item: dict, source: dict) -> list[dict]:
    mode = as_string(source.get("date_expansion"))
    if mode not in {"french_list", "french_range"}:
        return [item]
    date_variants = _french_date_variants(item.get("start_at"), mode)
    variants: list[dict] = []
    for start_at, end_at in date_variants:
        expanded = dict(item)
        expanded["start_at"] = start_at
        if end_at:
            expanded["end_at"] = end_at
            expanded["_date_only_end"] = True
        if len(date_variants) > 1:
            date_key = re.sub(r"[^a-z0-9]+", "-", start_at.lower()).strip("-")
            if expanded.get("external_id"):
                expanded["external_id"] = f"{expanded['external_id']}#{date_key}"
            if expanded.get("source_url"):
                expanded["source_url"] = f"{str(expanded['source_url']).split('#', 1)[0]}#date-{date_key}"
        variants.append(expanded)
    return variants


def html_cards_connector(source: dict) -> list[AuctionPayload]:
    url, selector, fields = source.get("url"), source.get("item_selector"), source.get("fields", {})
    if not url or not selector or not fields:
        raise ValueError("Le connecteur HTML exige 'url', 'item_selector' et 'fields'.")
    max_pages = min(int(source.get("max_pages", 1)), get_settings().max_pages_per_source)
    payloads: list[AuctionPayload] = []
    seen_urls: dict[str, AuctionPayload] = {}
    empty_pattern = as_string(source.get("empty_calendar_regex"))
    empty_confirmed = False
    with RespectfulHttpClient(source) as client:
        for page_index in range(1, max_pages + 1):
            page_url = url.format(page=page_index)
            response = client.get(page_url)
            configured_encoding = as_string(source.get("encoding"))
            html = response.content.decode(configured_encoding, errors="replace") if configured_encoding else response.text
            soup = BeautifulSoup(html, "html.parser")
            cards = soup.select(selector)
            if not cards:
                # An empty calendar is valid only when the source says so.
                # A maintenance page or changed selector must still fail.
                if page_index == 1 and empty_pattern:
                    empty_confirmed = bool(re.search(
                        empty_pattern, soup.get_text(" ", strip=True), flags=re.IGNORECASE
                    ))
                break
            for card in cards:
                card_text = card.get_text(" ", strip=True)
                include_pattern = as_string(source.get("include_card_regex"))
                exclude_pattern = as_string(source.get("exclude_card_regex"))
                if include_pattern and not re.search(include_pattern, card_text, flags=re.IGNORECASE):
                    continue
                if exclude_pattern and re.search(exclude_pattern, card_text, flags=re.IGNORECASE):
                    continue
                item = {name: _extract_field(card, spec, str(response.url)) for name, spec in fields.items()}
                if source.get("strict_cards") and not all(item.get(k) for k in ("title", "start_at", "source_url")):
                    raise ValueError("Fiche de vente incomplète : structure à vérifier.")
                if "city" in item and source.get("city_aliases"):
                    item["city"] = source["city_aliases"].get(item["city"], item["city"])
                exclude_title_pattern = as_string(source.get("exclude_title_regex"))
                if exclude_title_pattern and re.search(
                    exclude_title_pattern, item.get("title", ""), flags=re.IGNORECASE
                ):
                    continue
                for rule in source.get("category_rules", []):
                    if (
                        isinstance(rule, dict)
                        and re.search(as_string(rule.get("regex")), item.get("title", ""), flags=re.IGNORECASE)
                    ):
                        item["category"] = as_string(rule.get("category"))
                        break
                for variant in _html_item_variants(item, source):
                    payload = _payload_from_mapping(
                        variant, source, {name: name for name in variant}, str(response.url)
                    )
                    if not payload:
                        if source.get("strict_cards"):
                            raise ValueError("Fiche de vente illisible : structure à vérifier.")
                        continue
                    # Certaines sources répètent la dernière page au-delà du calendrier.
                    if source.get("deduplicate_pages"):
                        previous = seen_urls.get(payload.source_url)
                        if previous is not None:
                            if previous != payload:
                                raise ValueError("Deux fiches différentes partagent la même URL.")
                            continue
                        seen_urls[payload.source_url] = payload
                    payloads.append(payload)
    if not payloads and empty_pattern and not empty_confirmed:
        raise ValueError("Calendrier vide non confirmé par la source : structure à vérifier.")
    return payloads


def stock_encheres_calendar_connector(source: dict) -> list[AuctionPayload]:
    """Lit uniquement les prochaines dates publiées par Stock Enchères."""
    url = as_string(source.get("url"))
    if not url:
        raise ValueError("Le connecteur Stock Enchères exige 'url'.")
    defaults = _defaults(source)
    weekday_pattern = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)"
    date_pattern = (
        rf"(?:{weekday_pattern})?\s*(?P<day>\d{{1,2}})(?:er)?\s+"
        rf"(?P<month>{_FRENCH_MONTH_PATTERN})(?:\s+(?P<year>\d{{4}}))?"
        r"(?:\s+(?:à\s*)?(?P<hour>\d{1,2})\s*(?:h|heures?)(?P<minute>\d{0,2}))?"
    )
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    cards = BeautifulSoup(response.text, "html.parser").select("#prochaines-ventes .wrapper-icon")
    payloads: list[AuctionPayload] = []
    now = utcnow()
    for card in cards:
        text = re.sub(r"\s+", " ", card.get_text(" ", strip=True).replace("\xa0", " ")).strip()
        is_online = bool(re.search(r"\bonline\b|exclusivement en ligne", text, flags=re.IGNORECASE))
        match = re.search(rf"\bau\s+{date_pattern}", text, flags=re.IGNORECASE) if is_online else None
        match = match or re.search(date_pattern, text, flags=re.IGNORECASE)
        if match is None:
            continue
        year = int(match.group("year") or now.year)
        raw_date = (
            f"{match.group('day')} {match.group('month')} {year} "
            f"{match.group('hour') or '00'}:{match.group('minute') or '00'}"
        )
        start_at = parse_datetime(raw_date)
        if start_at is None:
            continue
        if match.group("year") is None and start_at < now - timedelta(days=30):
            try:
                start_at = start_at.replace(year=start_at.year + 1)
            except ValueError:
                start_at = start_at.replace(year=start_at.year + 1, day=28)
        format_key = "online" if is_online else "live"
        local_date = start_at.astimezone().strftime("%Y-%m-%d-%H%M")
        payloads.append(AuctionPayload(
            source_key=source["key"], source_name=source["name"],
            external_id=f"stock-{format_key}-{local_date}",
            start_time_known=bool(match.group("hour")), end_is_estimated=True,
            title=f"Vente {format_key} — Givors",
            auction_type="online",
            category=as_string(defaults.get("category")) or "Matériel professionnel",
            start_at=start_at,
            end_at=_end_at_with_default(source, start_at, ""),
            house_name=as_string(defaults.get("house_name")) or "Stock Enchères",
            postal_code=as_string(defaults.get("postal_code")),
            city=as_string(defaults.get("city")) or "Givors",
            country=as_string(defaults.get("country")) or "France",
            source_url=absolute_url(
                str(response.url), f"?vente={format_key}#prochaines-ventes"
            ),
        ))
    return payloads


def ave_calendar_connector(source: dict) -> list[AuctionPayload]:
    """Lit les ventes futures publiées directement sur le site officiel AVE."""
    url = as_string(source.get("url"))
    if not url:
        raise ValueError("Le connecteur AVE exige 'url'.")
    defaults = _defaults(source)
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    soup = BeautifulSoup(response.text, "html.parser")
    payloads: list[AuctionPayload] = []
    for card in soup.select("#siteContainer > .eight.columns > .row"):
        date_node = card.select_one(".calendar-date")
        title_node = card.select_one("h5")
        link_node = card.select_one('a[href*="/fr/catalogue/"]')
        if date_node is None or title_node is None or link_node is None:
            continue
        start_at = parse_datetime(date_node.get_text(" ", strip=True))
        href = as_string(link_node.get("href"))
        if start_at is None or not href:
            continue
        raw_title = re.sub(r"\s+", " ", title_node.get_text(" ", strip=True)).strip()
        lowered = raw_title.lower()
        if any(word in lowered for word in ["informatique", "ordinateur", "téléphonie"]):
            category = "Informatique"
        elif any(word in lowered for word in ["instrument", "musique"]):
            category = "Collections"
        elif any(word in lowered for word in ["mobilier", "objet d'art", "objets d'art"]):
            category = "Art et mobilier"
        else:
            category = "Matériel professionnel"
        postal_code = ""
        city = ""
        for paragraph in card.select(".nine.columns > p"):
            location = re.sub(r"\s+", " ", paragraph.get_text(" ", strip=True)).strip()
            if len(location) > 200:
                continue
            location_match = re.search(
                r"\b(?P<postal>\d{5})\s+(?P<city>[A-ZÀ-ÖØ-Ý][A-ZÀ-ÖØ-Ý'\- ]+)$",
                location,
            )
            if location_match:
                postal_code = location_match.group("postal")
                city = location_match.group("city").strip().title()
        external_match = re.search(r"/fr/catalogue/(\d+)/", href)
        payloads.append(AuctionPayload(
            source_key=source["key"], source_name=source["name"],
            external_id=external_match.group(1) if external_match else href,
            title="Vente AVE",
            start_time_known=has_explicit_time(date_node.get_text(" ", strip=True)),
            end_is_estimated=True, date_role=date_role(raw_title),
            auction_type=_auction_type(raw_title, "online"),
            category=category,
            start_at=start_at,
            end_at=_end_at_with_default(source, start_at, ""),
            house_name=as_string(defaults.get("house_name")) or "AVE",
            postal_code=postal_code or as_string(defaults.get("postal_code")),
            city=city or as_string(defaults.get("city")),
            country=as_string(defaults.get("country")) or "France",
            source_url=absolute_url(str(response.url), href),
        ))
    return payloads


def graves_calendar_connector(source: dict) -> list[AuctionPayload]:
    """Lit les prochaines ventes publiées par l'Hôtel des Ventes des Graves."""
    url = as_string(source.get("url"))
    if not url:
        raise ValueError("Le connecteur Hôtel des Ventes des Graves exige 'url'.")
    defaults = _defaults(source)
    date_pattern = re.compile(
        rf"(?P<day>\d{{1,2}})(?:er)?\s+(?P<month>{_FRENCH_MONTH_PATTERN})\s+"
        r"(?P<year>\d{4}).{0,35}?(?P<hour>\d{1,2})\s*[hH]\s*(?P<minute>\d{0,2})",
        re.IGNORECASE,
    )
    locations = (
        ("Le Pizou", "24700"),
        ("Capbreton", "40130"),
        ("Langon", "33210"),
        ("Portets", "33640"),
    )
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    soup = BeautifulSoup(response.text, "html.parser")
    payloads: list[AuctionPayload] = []
    now = utcnow()
    upcoming_grid = soup.select_one("main .elementor-widget-loop-grid")
    if upcoming_grid is None:
        return []
    for card in upcoming_grid.select(".e-loop-item"):
        link = card.select_one("h3 a[href]")
        if link is None:
            continue
        raw_title = re.sub(r"\s+", " ", link.get_text(" ", strip=True).replace("\xa0", " ")).strip()
        match = date_pattern.search(raw_title)
        href = as_string(link.get("href"))
        if match is None or not href:
            continue
        start_at = parse_datetime(
            f"{match.group('day')} {match.group('month')} {match.group('year')} "
            f"{match.group('hour')}:{match.group('minute') or '00'}"
        )
        if start_at is None or start_at < now:
            continue

        lowered = raw_title.lower()
        if re.search(r"\b(?:vins?|bouteilles?|châteaux?|chateaux?)\b", lowered):
            category = "Vins et spiritueux"
        elif any(word in lowered for word in ["mobilier", "tableau", "décoration", "decoration", "meuble"]):
            category = "Art et mobilier"
        elif any(word in lowered for word in ["livre", "bd", "timbre", "philatélie", "philatelie", "vintage", "tapis"]):
            category = "Collections"
        elif any(word in lowered for word in ["liquidation", "entreprise", "matériel", "materiel"]):
            category = "Matériel professionnel"
        else:
            category = as_string(defaults.get("category")) or "Ventes publiques"

        auction_type = _auction_type(raw_title, "physical")
        city = ""
        postal_code = ""
        for candidate_city, candidate_postal in locations:
            if candidate_city.lower() in lowered:
                city, postal_code = candidate_city, candidate_postal
                break
        if not city and auction_type == "online":
            city = as_string(defaults.get("city")) or "Portets"
            postal_code = as_string(defaults.get("postal_code")) or "33640"

        class_names = " ".join(card.get("class", []))
        external_match = re.search(r"\be-loop-item-(\d+)\b", class_names)
        external_id = external_match.group(1) if external_match else href
        source_url = absolute_url(str(response.url), href)
        if source.get("use_calendar_url_for_source_link"):
            source_url = absolute_url(str(response.url), f"#vente-{external_id}")
        category_label = "Vente aux enchères" if category == "Ventes publiques" else f"Vente — {category}"
        display_title = f"{category_label} n° {external_id} — {city}" if city else f"{category_label} n° {external_id}"
        payloads.append(AuctionPayload(
            source_key=source["key"], source_name=source["name"],
            external_id=external_id,
            dedup_hint=external_id,
            display_title=display_title,
            title="Vente Hôtel des Ventes des Graves",
            start_time_known=True, end_is_estimated=True, date_role=date_role(raw_title),
            auction_type=auction_type, category=category,
            start_at=start_at, end_at=_end_at_with_default(source, start_at, ""),
            house_name=as_string(defaults.get("house_name")) or "Hôtel des Ventes des Graves",
            postal_code=postal_code, city=city,
            country=as_string(defaults.get("country")) or "France",
            source_url=source_url,
        ))
    return payloads


def sectioned_html_dates_connector(source: dict) -> list[AuctionPayload]:
    """Lit un calendrier simple composé de titres de lieux suivis de listes de dates."""
    url = as_string(source.get("url"))
    section_selector = as_string(source.get("section_selector"))
    if not url or not section_selector:
        raise ValueError("Le connecteur sectioned_html_dates exige 'url' et 'section_selector'.")
    heading_selector = as_string(source.get("heading_selector")) or "h3"
    item_selector = as_string(source.get("item_selector")) or "li"
    city_map = source.get("city_map", {}) if isinstance(source.get("city_map"), dict) else {}
    defaults = _defaults(source)
    date_pattern = re.compile(rf"\b\d{{1,2}}(?:er)?\s+(?:{_FRENCH_MONTH_PATTERN})\s+\d{{4}}\b", re.IGNORECASE)
    payloads: list[AuctionPayload] = []
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
    soup = BeautifulSoup(response.text, "html.parser")
    section = soup.select_one(section_selector)
    if section is None:
        return []
    for heading in section.select(heading_selector):
        heading_text = heading.get_text(" ", strip=True)
        city = as_string(city_map.get(heading_text))
        if not city:
            continue
        sibling = heading.find_next_sibling()
        while sibling is not None and sibling.name not in {"h2", "h3", "h4"}:
            for item in sibling.select(item_selector) if hasattr(sibling, "select") else []:
                date_text = item.get_text(" ", strip=True)
                if not date_pattern.search(date_text):
                    continue
                start_at = parse_datetime(date_text)
                if start_at is None:
                    continue
                fragment = re.sub(r"[^a-z0-9]+", "-", f"{city}-{start_at.isoformat()}".lower()).strip("-")
                source_url = absolute_url(str(response.url), f"#{fragment}")
                payloads.append(AuctionPayload(
                    source_key=source["key"], source_name=source["name"],
                    external_id=fragment,
                    start_time_known=has_explicit_time(date_text), end_is_estimated=True,
                    title=as_string(defaults.get("title")) or f"Vente aux enchères — {city}",
                    auction_type=_auction_type(defaults.get("auction_type", "physical")),
                    category=as_string(defaults.get("category")) or "Divers",
                    start_at=start_at,
                    end_at=_end_at_with_default(source, start_at, ""),
                    house_name=as_string(defaults.get("house_name")),
                    city=city,
                    country=as_string(defaults.get("country")) or "France",
                    source_url=source_url,
                ))
            sibling = sibling.find_next_sibling()
    return payloads


def _json_object(value: object) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(as_string(value))
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _future_french_datetime(text: str, published_at: object):
    """Prend la première date d'adjudication future trouvée dans une annonce BODACC."""
    normalized = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
    published = parse_datetime(published_at) or utcnow()
    now = utcnow()
    pattern = re.compile(
        rf"(?P<day>\d{{1,2}})(?:er)?\s+(?P<month>{_FRENCH_MONTH_PATTERN})\s+"
        r"(?P<year>\d{4})(?:\s+(?:à|a)\s+(?P<hour>\d{1,2})\s*(?:h|:|heures?)\s*(?P<minute>\d{0,2}))?",
        flags=re.IGNORECASE,
    )
    candidates = []
    for match in pattern.finditer(normalized):
        raw = f"{match.group('day')} {match.group('month')} {match.group('year')}"
        if match.group("hour"):
            raw += f" {match.group('hour')}:{match.group('minute') or '00'}"
        parsed = parse_datetime(raw)
        if parsed and parsed >= published - timedelta(days=1) and parsed >= now - timedelta(hours=24):
            candidates.append(parsed)
    return min(candidates) if candidates else None


def bodacc_auctions_connector(source: dict) -> list[AuctionPayload]:
    """Surveille les rares ventes judiciaires annoncées dans l'open data BODACC."""
    base_url = as_string(source.get("url"))
    if not base_url:
        raise ValueError("Le connecteur BODACC exige 'url'.")
    lookback_days = max(30, min(730, int(source.get("lookback_days", 180))))
    since = (utcnow() - timedelta(days=lookback_days)).date().isoformat()
    params = urlencode({
        "where": (
            f"dateparution >= date'{since}' and ("
            'search(divers, "vente aux enchères") or '
            'search(divers, "enchères publiques") or '
            'search(divers, "adjudication"))'
        ),
        "order_by": "dateparution desc",
        "limit": 100,
    })
    with RespectfulHttpClient(source) as client:
        data = client.get(f"{base_url}?{params}").json()
    results = data.get("results", []) if isinstance(data, dict) else []
    payloads: list[AuctionPayload] = []
    for row in results if isinstance(results, list) else []:
        if not isinstance(row, dict):
            continue
        details = _json_object(row.get("divers"))
        title = as_string(details.get("titreAnnonce"))
        content = as_string(details.get("contenuAnnonce"))
        if not any(word in title.lower() for word in ("ench", "adjudicat")) or not content:
            continue
        start_at = _future_french_datetime(f"{title} {content}", row.get("dateparution"))
        source_url = absolute_url(base_url, as_string(row.get("url_complete")))
        if not start_at or not source_url:
            continue
        tribunal = ""
        tribunal_match = re.search(
            r"TRIBUNAL(?:\s+JUDICIAIRE|\s+DE\s+COMMERCE)?\s+(?:DE|D['’])\s*([A-ZÀ-Ÿ][A-ZÀ-Ÿ'\-’ ]{1,50})",
            content,
        )
        if tribunal_match:
            tribunal = f"Tribunal de {tribunal_match.group(1).strip().title()}"
        payloads.append(AuctionPayload(
            source_key=source["key"], source_name=source["name"],
            external_id=as_string(row.get("id")), title=title,
            auction_type="physical", category="Ventes judiciaires",
            start_time_known=False, end_is_estimated=True,
            start_at=start_at, end_at=start_at + timedelta(hours=8),
            house_name=tribunal or "BODACC", country="France",
            source_url=source_url,
        ))
    return payloads


def vpauto_calendar_connector(source: dict) -> list[AuctionPayload]:
    """Une fiche par séance, année explicite vérifiée sur sa page officielle.

    Ni les lots, ni les photographies, ni les descriptions ne sont conservés.
    Les cartes « dernière chance » et sans horaire sont exclues.
    """
    url = as_string(source.get("url"))
    payloads = []
    seen = set()
    with RespectfulHttpClient(source) as client:
        response = client.get(url)
        cards = BeautifulSoup(response.text, "html.parser").select(".prochaine-vente")
        if not cards:
            raise ValueError("Calendrier VPauto introuvable : structure à vérifier.")
        for card in cards:
            heading = card.select_one("h2 .color07")
            city_node = card.select_one("h2 .color15")
            hour_node = card.select_one(".bt-horaires .titre01")
            link = card.select_one("a.lien-voir-vente[href]")
            mode_node = card.select_one(".sale-block-icon-and-type img[alt]")
            if not all((heading, city_node, hour_node, link, mode_node)):
                continue
            hour = hour_node.get_text(strip=True)
            if not re.fullmatch(r"\d{2}:\d{2}", hour):
                continue
            source_url = absolute_url(str(response.url), link["href"])
            if source_url in seen:
                continue
            if len(seen) >= min(12, int(source.get("max_calendar_sales", 8))):
                break
            seen.add(source_url)
            detail = client.get(source_url)
            badge = BeautifulSoup(detail.text, "html.parser").select_one(
                'span.btn11:has(a[href="/recherche/supprimer/sale"])'
            )
            date_match = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", badge.get_text(" ", strip=True) if badge else "")
            if not date_match:
                raise ValueError("Date ou horaire VPauto non vérifiable : collecte non publiée.")
            start = parse_datetime(f"{date_match[1]} {hour}")
            short = heading.get_text(" ", strip=True).lower()
            local = to_paris(start) if start else None
            months = ["janv", "fevr", "mars", "avr", "mai", "juin", "juil", "aout", "sept", "oct", "nov", "dec"]
            short_key = slugify(short)
            if not local or not re.search(rf"(?:^|\D)0?{local.day}(?:\D|$)", short) or months[local.month - 1] not in short_key:
                raise ValueError("Date VPauto incohérente entre calendrier et page de vente.")
            if start + timedelta(hours=6) < utcnow():
                continue
            mode = mode_node["alt"].lower()
            auction_type = "hybrid" if "salle" in mode and "live" in mode else "online" if "online" in mode or "live" in mode else "physical"
            external_id = source_url.rstrip("/").split("/")[-1]
            payloads.append(AuctionPayload(
                source_key=source["key"], source_name=source["name"],
                title="Vente de véhicules", category="Véhicules", house_name="VPauto",
                start_time_known=True, end_is_estimated=True, date_role="start",
                start_at=start, end_at=start + timedelta(hours=6),
                city=city_node.get_text(" ", strip=True).title(), auction_type=auction_type,
                source_url=source_url, external_id=external_id, dedup_hint=external_id,
            ))
    return payloads


CONNECTORS = {
    "idfacto_professional": idfacto_professional_calendar,
    "arras_judicial": arras_judicial_calendar,
    "demo": demo_connector, "rss": rss_connector, "json_api": json_api_connector,
    "jsonld": jsonld_connector, "sitemap_jsonld": sitemap_jsonld_connector,
    "html_cards": html_cards_connector, "csv": csv_connector,
    "stock_encheres_calendar": stock_encheres_calendar_connector,
    "ave_calendar": ave_calendar_connector,
    "graves_calendar": graves_calendar_connector,
    "sectioned_html_dates": sectioned_html_dates_connector,
    "bodacc_auctions": bodacc_auctions_connector,
    "vpauto_calendar": vpauto_calendar_connector,
}


def run_connector(source: dict) -> list[AuctionPayload]:
    if as_string(source.get("rights_basis")) not in ALLOWED_RIGHTS_BASES:
        raise PermissionError("Source non activable sans base d'utilisation déclarée.")
    commercial_status = as_string(source.get("commercial_use_status")).lower() or "unknown"
    if commercial_status not in {"allowed", "unknown", "prohibited"}:
        raise ValueError(f"Statut d'usage commercial invalide: {commercial_status}")
    if get_settings().ads_enabled and commercial_status == "prohibited":
        raise PermissionError("Cette source interdit explicitement l'usage commercial.")
    connector = CONNECTORS.get(source.get("connector"))
    if connector is None:
        raise ValueError(f"Connecteur inconnu: {source.get('connector')}")
    return connector(source)

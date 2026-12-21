from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import UTC, date, datetime
from html import unescape
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser

PARIS = ZoneInfo("Europe/Paris")

FRENCH_DEPARTMENTS_BY_REGION = {
    "Auvergne-Rhône-Alpes": {"01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74"},
    "Bourgogne-Franche-Comté": {"21", "25", "39", "58", "70", "71", "89", "90"},
    "Bretagne": {"22", "29", "35", "56"},
    "Centre-Val de Loire": {"18", "28", "36", "37", "41", "45"},
    "Corse": {"2A", "2B"},
    "Grand Est": {"08", "10", "51", "52", "54", "55", "57", "67", "68", "88"},
    "Hauts-de-France": {"02", "59", "60", "62", "80"},
    "Île-de-France": {"75", "77", "78", "91", "92", "93", "94", "95"},
    "Normandie": {"14", "27", "50", "61", "76"},
    "Nouvelle-Aquitaine": {"16", "17", "19", "23", "24", "33", "40", "47", "64", "79", "86", "87"},
    "Occitanie": {"09", "11", "12", "30", "31", "32", "34", "46", "48", "65", "66", "81", "82"},
    "Pays de la Loire": {"44", "49", "53", "72", "85"},
    "Provence-Alpes-Côte d’Azur": {"04", "05", "06", "13", "83", "84"},
    "Guadeloupe": {"971"},
    "Martinique": {"972"},
    "Guyane": {"973"},
    "La Réunion": {"974"},
    "Mayotte": {"976"},
}

# Repli pour les calendriers qui publient une ville, mais aucun code postal.
FRENCH_CITY_REGIONS = {
    "agen": "Nouvelle-Aquitaine",
    "aix en provence": "Provence-Alpes-Côte d’Azur",
    "angers": "Pays de la Loire",
    "auteuil": "Île-de-France",
    "bordeaux": "Nouvelle-Aquitaine",
    "beaune": "Bourgogne-Franche-Comté",
    "capbreton": "Nouvelle-Aquitaine",
    "cadaujac": "Nouvelle-Aquitaine",
    "cannes": "Provence-Alpes-Côte d’Azur",
    "caen": "Normandie",
    "carcassonne": "Occitanie",
    "chateau la valliere": "Centre-Val de Loire",
    "deauville": "Normandie",
    "lille": "Hauts-de-France",
    "langon": "Nouvelle-Aquitaine",
    "le pizou": "Nouvelle-Aquitaine",
    "lyon": "Auvergne-Rhône-Alpes",
    "marseille": "Provence-Alpes-Côte d’Azur",
    "metz": "Grand Est",
    "montargis": "Centre-Val de Loire",
    "montelimar": "Auvergne-Rhône-Alpes",
    "montpellier": "Occitanie",
    "le perreux sur marne": "Île-de-France",
    "manosque": "Provence-Alpes-Côte d’Azur",
    "nantes": "Pays de la Loire",
    "nice": "Provence-Alpes-Côte d’Azur",
    "noyal chatillon sur seiche": "Bretagne",
    "rouen": "Normandie",
    "rennes": "Bretagne",
    "paris": "Île-de-France",
    "portets": "Nouvelle-Aquitaine",
    "saint cloud": "Île-de-France",
    "saumur": "Pays de la Loire",
    "sarrola carcopino": "Corse",
    "savonnieres": "Centre-Val de Loire",
    "soissons": "Hauts-de-France",
    "strasbourg": "Grand Est",
    "toulouse": "Occitanie",
    "tours": "Centre-Val de Loire",
    "troyes": "Grand Est",
    "vendargues": "Occitanie",
    "vendeville": "Hauts-de-France",
    "vendome": "Centre-Val de Loire",
}

# Centres-villes indicatifs des lieux actuellement publiés par les sources.
FRENCH_CITY_COORDINATES = {
    "agen": (44.2030, 0.6170),
    "aix en provence": (43.5297, 5.4474),
    "angers": (47.4784, -0.5632),
    "auteuil": (48.8470, 2.2520),
    "belfort": (47.6397, 6.8638),
    "besancon": (47.2378, 6.0241),
    "bordeaux": (44.8378, -0.5792),
    "beaune": (47.0240, 4.8380),
    "capbreton": (43.6422, -1.4287),
    "cadaujac": (44.7544, -0.5308),
    "cannes": (43.5528, 7.0174),
    "caen": (49.1829, -0.3707),
    "carcassonne": (43.2130, 2.3491),
    "chateau la valliere": (47.5470, 0.3250),
    "deauville": (49.3600, 0.0740),
    "lille": (50.6292, 3.0573),
    "langon": (44.5531, -0.2494),
    "le pizou": (45.0258, 0.0633),
    "lyon": (45.7640, 4.8357),
    "marseille": (43.2965, 5.3698),
    "metz": (49.1193, 6.1757),
    "montargis": (48.0000, 2.7500),
    "montelimar": (44.5588, 4.7509),
    "montpellier": (43.6108, 3.8767),
    "le perreux sur marne": (48.8400, 2.5040),
    "manosque": (43.8340, 5.7830),
    "mantes la jolie": (48.9890, 1.7140),
    "nantes": (47.2184, -1.5536),
    "nice": (43.7102, 7.2620),
    "noyal chatillon sur seiche": (48.0440, -1.6590),
    "rouen": (49.4432, 1.0993),
    "rennes": (48.1173, -1.6778),
    "paris": (48.8566, 2.3522),
    "portets": (44.6972, -0.4247),
    "saint cloud": (48.8450, 2.2180),
    "saumur": (47.2600, -0.0770),
    "sarrola carcopino": (42.0290, 8.8420),
    "savonnieres": (47.3460, 0.5490),
    "soissons": (49.3817, 3.3236),
    "strasbourg": (48.5734, 7.7521),
    "stains": (48.9560, 2.3820),
    "toulouse": (43.6047, 1.4442),
    "tours": (47.3941, 0.6848),
    "troyes": (48.2973, 4.0744),
    "vendargues": (43.6577, 3.9707),
    "vendeville": (50.5770, 3.0780),
    "vendome": (47.7930, 1.0660),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    # SQLite restitue les DateTime en valeurs naïves alors qu'elles ont été
    # normalisées en UTC avant l'écriture.
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_datetime(value: object, default_tz: ZoneInfo = PARIS) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime.min.time())
    else:
        text = str(value).strip()
        if not text:
            return None
        text = re.sub(
            r"\b(?:à|a)\s*(\d{1,2})\s*h(?:eures?)?\s*(\d{0,2})\b",
            lambda match: f"{match.group(1)}:{match.group(2) or '00'}",
            text,
            flags=re.IGNORECASE,
        )
        french_months = {
            "janvier": "January", "février": "February", "fevrier": "February",
            "mars": "March", "avril": "April", "mai": "May", "juin": "June",
            "juillet": "July", "août": "August", "aout": "August",
            "septembre": "September", "octobre": "October",
            "novembre": "November", "décembre": "December", "decembre": "December",
        }
        for french, english in french_months.items():
            text = re.sub(rf"\b{french}\b", english, text, flags=re.IGNORECASE)
        try:
            if re.match(r"^\d{4}-\d{2}-\d{2}(?:[T\s]|$)", text):
                parsed = date_parser.isoparse(text)
            else:
                parsed = date_parser.parse(text, dayfirst=True, fuzzy=True)
        except (ValueError, TypeError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(UTC)


def to_paris(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(PARIS)


def format_fr_datetime(value: datetime | None, with_year: bool = True) -> str:
    localized = to_paris(value)
    if localized is None:
        return "Date à confirmer"
    months = [
        "janvier", "février", "mars", "avril", "mai", "juin",
        "juillet", "août", "septembre", "octobre", "novembre", "décembre",
    ]
    year = f" {localized.year}" if with_year else ""
    return f"{localized.day} {months[localized.month - 1]}{year} à {localized:%H:%M}"


def normalize_text(value: str) -> str:
    value = unescape(value or "").strip().lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


UNKNOWN_CITIES = {"", "adresse non renseignee", "ville non renseignee", "non renseigne",
                  "non renseignee", "lieu non renseigne", "adresse a venir", "lieu a definir",
                  "a definir", "a confirmer", "non precise", "non precisee", "inconnu", "inconnue",
                  "en ligne", "internet", "online", "france", "nc", "n c",
                  "lieu tenu secret", "lieu secret", "multi sites", "multisites"}


def clean_city(value: str) -> str:
    return "" if normalize_text(value) in UNKNOWN_CITIES else (value or "").strip()


def infer_french_region(postal_code: str = "", city: str = "") -> str:
    """Trouve une région depuis un code postal, puis depuis une ville connue."""
    postal = re.sub(r"[^0-9A-Z]", "", (postal_code or "").upper().replace("O", "0"))
    department = postal[:3] if postal.startswith(("97", "98")) else postal[:2]
    for region, departments in FRENCH_DEPARTMENTS_BY_REGION.items():
        if department in departments:
            return region

    normalized_city = normalize_text(city)
    for raw_part in re.split(r"\s*/\s*|\s+-\s+", city or ""):
        part = normalize_text(raw_part)
        if part in FRENCH_CITY_REGIONS:
            return FRENCH_CITY_REGIONS[part]
    return FRENCH_CITY_REGIONS.get(normalized_city, "")


def infer_french_coordinates(city: str = "") -> tuple[str | None, str | None]:
    """Retourne le centre indicatif d'une ville connue sans appel réseau."""
    normalized_city = normalize_text(city)
    for raw_part in re.split(r"\s*/\s*|\s+-\s+", city or ""):
        coordinates = FRENCH_CITY_COORDINATES.get(normalize_text(raw_part))
        if coordinates:
            return str(coordinates[0]), str(coordinates[1])
    coordinates = FRENCH_CITY_COORDINATES.get(normalized_city)
    return (str(coordinates[0]), str(coordinates[1])) if coordinates else (None, None)


def slugify(value: str, max_length: int = 96) -> str:
    slug = normalize_text(value).replace(" ", "-")
    slug = slug.strip("-")[:max_length].rstrip("-")
    return slug or "vente-aux-encheres"


def make_dedup_key(title: str, start_at: datetime, city: str, house_name: str) -> str:
    date_key = ensure_utc(start_at).strftime("%Y-%m-%d-%H")
    raw = "|".join(
        [normalize_text(title), date_key, normalize_text(city), normalize_text(house_name)]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make_hash(value: object) -> str:
    return hashlib.sha256(repr(value).encode("utf-8")).hexdigest()


def clean_html(value: str, max_length: int = 1200) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    text = unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_length]


def absolute_url(base: str, value: str) -> str:
    if not value:
        return ""
    resolved = urljoin(base, value.strip())
    parsed = urlparse(resolved)
    return resolved if parsed.scheme in {"http", "https"} and parsed.netloc else ""


def dotted_get(payload: object, path: str, default: object = None) -> object:
    current = payload
    if not path:
        return current
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part, default)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if 0 <= index < len(current) else default
        else:
            return default
        if current is None:
            return default
    return current


def as_string(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(as_string(item) for item in value if item is not None)
    if isinstance(value, dict):
        return as_string(value.get("name") or value.get("text") or value.get("url") or "")
    return str(value).strip()

"""Recherche locale de communes et distances indicatives, sans appel externe visiteur.

communes.json : API geo.api.gouv.fr, relevé du 6 septembre 2026,
champs nom, code, codesPostaux, centre, population (Licence Ouverte).
"""
from functools import lru_cache
import json
import re
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from sqlalchemy import select

from app.models import Auction
from app.utils import clean_city, normalize_text


@lru_cache(maxsize=1)
def communes():
    rows = json.loads(Path(__file__).with_name("communes.json").read_text())
    places = []
    for row in rows:
        coordinates = (row.get("centre") or {}).get("coordinates")
        if not coordinates or len(coordinates) != 2:
            continue
        postal = row.get("codesPostaux") or []
        label = f"{row['nom']} ({postal[0] if postal else row['code']})"
        places.append({"name": row["nom"], "code": row["code"], "label": label,
                       "key": normalize_text(row["nom"]), "label_key": normalize_text(label),
                       "postal": postal, "lat": coordinates[1], "lon": coordinates[0],
                       "population": row.get("population") or 0})
    return sorted(places, key=lambda row: row["population"], reverse=True)


def search_places(query: str, limit: int = 10):
    key = normalize_text(query)
    if len(key) < 2:
        return []
    matches = [row for row in communes() if row["key"].startswith(key)
               or any(postal.startswith(key) for postal in row["postal"])]
    matches.sort(key=lambda row: (row["key"] != key, -row["population"]))
    return matches[:limit]


@lru_cache(maxsize=2048)
def resolve_place(query: str, postal: str = ""):
    key = normalize_text(query)
    if not key:
        return None
    matches = [row for row in communes() if key in (row["key"], row["label_key"], row["code"])]
    if postal:
        matches = [row for row in matches if postal in row["postal"]]
    # Une commune homonyme exige un code postal : pas de localisation inventée.
    return matches[0] if len(matches) == 1 else None


@lru_cache(maxsize=2048)
def resolve_search_place(query: str):
    key = query.strip()
    if len(key) == 5 and key.isascii() and key.isdigit():
        matches = [row for row in communes() if key in row["postal"]]
        return matches[0] if len(matches) == 1 else None
    return resolve_place(key)


def auction_place(city: str, postal: str = "") -> tuple[str, str]:
    """Distingue commune, code postal et libellé de plusieurs sites."""
    city = clean_city(city)
    if " / " in city:
        return "", postal
    prefix = re.fullmatch(r"(\d{5})\s+(.+)", city)
    if prefix and resolve_place(prefix[2], prefix[1]):
        return prefix[2], prefix[1]
    if normalize_text(city) == "cap d antibes" and postal in {"", "06", "06160"}:
        return "Antibes", "06160"
    return city, postal


def distance_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    a = sin((lat2-lat1)/2)**2 + cos(lat1)*cos(lat2)*sin((lon2-lon1)/2)**2
    return 6371.0088 * 2 * asin(sqrt(min(1, max(0, a))))


def nearby_ids(db, place, radius: int):
    return list(nearby_distances(db, place, radius))


def nearby_distances(db, place, radius: int):
    found = {}
    for row in db.execute(select(Auction.id, Auction.city, Auction.postal_code,
                                  Auction.latitude, Auction.longitude)):
        if not clean_city(row.city):
            continue
        try:
            lat, lon = float(row.latitude), float(row.longitude)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
        except (ValueError, TypeError):
            candidate = resolve_place(row.city, row.postal_code)
            if candidate is None:
                continue
            lat, lon = candidate["lat"], candidate["lon"]
        distance = distance_km(place["lat"], place["lon"], lat, lon)
        if distance <= radius:
            found[row.id] = distance
    return found

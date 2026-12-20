"""Territoires issus des communes et codes postaux publiés par la source."""
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re

from app.geography import resolve_place
from app.utils import normalize_text, slugify


@lru_cache(maxsize=1)
def departments():
    return json.loads(Path(__file__).with_name("departments.json").read_text())["departments"]


def department_code(postal_code, city=""):
    postal = str(postal_code or "").strip()
    if not re.fullmatch(r"\d{5}", postal):
        return ""
    if postal.startswith("20"):
        place = resolve_place(city, postal)
        code = place["code"][:2] if place else ""
    else:
        code = postal[:3] if postal.startswith("97") else postal[:2]
    return code if code in departments() else ""


def local_catalog(rows):
    groups = {"region": {}, "departement": {}}
    for row in rows:
        code = department_code(row.postal_code, row.city)
        territories = [("region", row.region, row.region)]
        if code:
            territories.append(("departement", departments()[code], f"{departments()[code]} ({code})"))
        precise = not row.end_at or (row.end_at - row.start_at).days <= 7
        for kind, name, label in territories:
            if not name:
                continue
            slug = slugify(name)
            group = groups[kind].setdefault(slug, {"label": label, "name": name, "slug": slug, "ids": [], "precise": 0, "cities": Counter(), "kind": kind, "url": f"/brocantes/{kind}/{slug}"})
            group["ids"].append(row.id)
            group["precise"] += int(precise)
            if row.city:
                group["cities"][row.city] += 1
    return groups


def published_places(catalog):
    return {kind: sorted((g for g in groups.values() if g["precise"] >= 3), key=lambda g: normalize_text(g["label"])) for kind, groups in catalog.items()}

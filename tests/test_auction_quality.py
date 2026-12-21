from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path

from bs4 import BeautifulSoup
import pytest

import app.main as main
from app.geography import auction_place
from app.ingestion.connectors import _french_date_variants
from app.ingestion.service import upsert_payload
from app.ingestion.types import AuctionPayload
from app.ingestion.validation import validate_payload_source_date
from app.utils import PARIS, utcnow
from test_local_improvements import local_site


def sale(city, delay):
    return AuctionPayload(
        source_key="test", source_name="Test", city=city, category="Véhicules",
        title="Vente", house_name="Maison test", start_at=utcnow() + timedelta(days=delay),
        source_url=f"https://example.test/vente/{delay}",
    )


@pytest.mark.parametrize("text,first,last", [
    ("18 septembre 2026 au 20 mai 2027", "18 septembre 2026", "20 mai 2027"),
    ("29 juin au 31 décembre 2026", "29 juin 2026", "31 décembre 2026"),
    ("30 décembre au 2 janvier 2027", "30 décembre 2026", "2 janvier 2027"),
    ("1er au 3 juin 2027", "1 juin 2027", "3 juin 2027"),
])
def test_french_ranges(text, first, last):
    assert _french_date_variants(text, "french_range") == [(first, last + " 23:59")]


def test_conflicting_dates_only_block_the_disputed_period():
    sources = json.loads((Path(__file__).parents[1] / "config/sources.json").read_text())
    source = next(s for s in sources if s["key"] == "agrasc-official-real-estate")
    payload = sale("Antibes", 1)
    payload.source_url = "https://lesnotairesdutrocadero.fr/appel_d_offre/domaine-dexception-antibes/"
    payload.start_at = datetime(2026, 9, 18, tzinfo=PARIS)
    payload.end_at = datetime(2027, 5, 20, 23, 59, tzinfo=PARIS)
    assert validate_payload_source_date(payload, source).code == "date_conflict"
    payload.end_at = datetime(2026, 11, 20, tzinfo=PARIS)
    assert validate_payload_source_date(payload, source) is None
    payload.end_at = payload.start_at - timedelta(days=1)
    assert validate_payload_source_date(payload, {"source_url_date_policy": "ignore"}).code == "invalid_date_range"


@pytest.mark.parametrize("raw,expected", [
    ("33000 Bordeaux", ("Bordeaux", "33000")),
    ("Cap d’Antibes", ("Antibes", "06160")),
    ("Nice / Paris", ("", "")),
    ("La Roche-sur-Yon", ("La Roche-sur-Yon", "")),
])
def test_auction_place(raw, expected):
    assert auction_place(raw) == expected


def test_placeholder_locations_keep_their_sales_but_not_city_pages(local_site):
    client, factory = local_site
    with factory() as db:
        for i, city in enumerate(["Lieu tenu secret", "Multi-Sites"], 1):
            _, auction = upsert_payload(db, sale(city, i), utcnow())
            assert not auction.city and not auction.latitude and not auction.longitude
        db.commit()
    assert len(BeautifulSoup(client.get("/").text, "html.parser").select(".auction-card")) == 2
    for url in ["/villes", "/sitemap.xml"]:
        response = client.get(url)
        assert "/ville/lieu-tenu-secret" not in response.text
        assert "/ville/multi-sites" not in response.text


def test_nearby_sales_are_separate_and_yield_to_local_sales(local_site):
    client, factory = local_site
    links = []
    with factory() as db:
        for delay in range(1, 8):
            _, auction = upsert_payload(db, sale("Bordeaux" if delay == 1 else "Villeurbanne", delay), utcnow())
            if delay == 2:
                for listing in auction.listings:
                    listing.is_active = False
            if delay >= 3:
                links.append(f"/encheres/{auction.id}/{auction.slug}")
        db.commit()
    soup = BeautifulSoup(client.get("/ville/lyon").text, "html.parser")
    assert [a["href"] for a in soup.select(".local-options li a")] == links[:4]
    assert not soup.select(".auction-card, .hero-stat, input[name=city]")
    data = json.loads(soup.select_one('script[type="application/ld+json"]').string)
    assert data[0]["mainEntity"]["numberOfItems"] == 0
    assert client.get(links[0]).status_code == 200
    with factory() as db:
        upsert_payload(db, sale("Lyon", 8), utcnow())
        db.commit()
    soup = BeautifulSoup(client.get("/ville/lyon").text, "html.parser")
    assert not soup.select(".local-options")
    assert len(soup.select(".auction-card")) == 1
    assert soup.select_one('.jump-sales[href="#ventes"]').text == "Voir la vente ↓"


def test_repeated_titles_remain_distinct_across_pages(local_site, monkeypatch):
    client, factory = local_site
    monkeypatch.setattr(main, "settings", replace(main.settings, items_per_page=1))
    with factory() as db:
        for day in (1, 2):
            upsert_payload(db, sale("Bordeaux", day), utcnow())
        db.commit()
    titles = []
    for path in ("/", "/?page=2"):
        soup = BeautifulSoup(client.get(path).text, "html.parser")
        link = soup.select_one(".auction-card h2 a")
        detail = BeautifulSoup(client.get(link["href"]).text, "html.parser")
        assert link.select_one(".sale-session").text == detail.select_one("h1 .sale-session").text
        titles.append(link.get_text(" ", strip=True))
    assert titles[0] != titles[1]

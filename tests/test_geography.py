from datetime import timedelta
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.geography import distance_km, resolve_place, search_places
from app.ingestion.service import clean_unknown_cities, upsert_payload
from app.ingestion.types import AuctionPayload
from app.main import app
from app.models import Auction
from app.utils import clean_city, ensure_utc, utcnow


def test_places_are_not_limited_to_existing_auction_cities():
    place = resolve_place("Montélimar")
    assert place and place["name"] == "Montélimar"
    assert resolve_place(search_places("26200")[0]["label"])["code"] == place["code"]
    assert resolve_place("Saint-Denis") is None  # homonymes, pas de choix arbitraire
    assert len(search_places("saint")) <= 10
    assert search_places("x") == []
    assert resolve_place("commune qui n'existe pas") is None
    assert 120 < distance_km(45.764, 4.8357, 44.5588, 4.7509) < 140
    assert distance_km(45, 4, 45, 4) == 0


@pytest.fixture
def geo_client():
    with TestClient(app) as client:
        ids = {}
        with SessionLocal() as db:
            for city, days in [("Montélimar", 2), ("Valence", 12), ("Paris", 3), ("Adresse non renseignée", 2)]:
                payload = AuctionPayload(
                    source_key="geo-tests", source_name="Source géographique de test",
                    title="Vente de test", start_at=utcnow() + timedelta(days=days),
                    source_url=f"https://example.fr/geo/{days}/{len(ids)}", house_name="__nearby_tests__",
                    city=city, postal_code="26000" if city == "Valence" else "", category="Véhicules",
                )
                _, auction = upsert_payload(db, payload, utcnow())
                ids[city] = auction.id
            db.commit()
        yield client, ids
        with SessionLocal() as db:
            for auction_id in ids.values():
                auction = db.get(Auction, auction_id)
                if auction:
                    db.delete(auction)
            db.commit()


def test_radius_filters_and_rss_keep_the_same_selection(geo_client):
    client, ids = geo_client
    params = {"q": "__nearby_tests__", "near": "Montélimar", "radius": "25"}
    result = client.get("/api/auctions", params=params).json()
    assert [row["id"] for row in result["items"]] == [ids["Montélimar"]]
    params["radius"] = "50"
    result = client.get("/api/auctions", params=params).json()
    assert {row["id"] for row in result["items"]} == {ids["Montélimar"], ids["Valence"]}
    feed = ET.fromstring(client.get("/rss.xml", params=params).text)
    assert len(feed.findall("./channel/item")) == 2
    params["date"] = "7"
    assert client.get("/api/auctions", params=params).json()["count"] == 1
    assert len(ET.fromstring(client.get("/rss.xml", params=params).text).findall("./channel/item")) == 1
    assert client.get("/api/auctions", params={**params, "radius": "-1"}).status_code == 400
    page = client.get("/", params={**params, "city": "Paris"}).text
    assert 'name="city"' not in page  # la nouvelle commune remplace l'ancien point de carte
    assert "__nearby_tests__" in page and 'class="card-organizer"' in page
    assert "Montélimar · 50 km" in page


def test_no_results_offer_opt_in_alternatives_without_changing_filters(geo_client):
    client, _ = geo_client
    page = client.get("/", params={"q": "__nearby_tests__", "near": "Montélimar", "radius": "25", "date": "1"})
    soup = BeautifulSoup(page.text, "html.parser")
    assert not soup.select("[data-auction-card]")
    assert soup.select_one('select[name="date"] option[selected]')["value"] == "1"
    link = soup.select_one(".search-alternatives a")
    assert link and "Voir toutes les dates" in link.text
    target = urlsplit(link["href"])
    assert "date=" not in target.query
    assert client.get("/api/auctions?" + target.query).json()["count"] == 1


def test_invalid_or_ambiguous_place_never_returns_nationwide_results(geo_client):
    client, _ = geo_client
    for place in ("Saint-Denis", "villeimaginairexyz"):
        params = {"near": place, "radius": "25"}
        assert client.get("/api/auctions", params=params).json()["count"] == 0
        assert 'class="location-error"' in client.get("/", params=params).text
    suggestions = client.get("/api/cities?q=Montélimar").json()["items"]
    assert suggestions and resolve_place(suggestions[0]["label"])


def test_unknown_city_cleanup_preserves_sale_and_next_import_id(geo_client):
    client, ids = geo_client
    auction_id = ids["Adresse non renseignée"]
    with SessionLocal() as db:
        auction = db.get(Auction, auction_id)
        assert auction.city == "" and auction.latitude is None
        auction.city = "Adresse non renseignée"  # simule une ancienne fiche
        auction.latitude, auction.longitude = "48.85", "2.35"
        payload = AuctionPayload(source_key="geo-tests", source_name="Source géographique de test",
            title="Vente de test", start_at=ensure_utc(auction.start_at), source_url=auction.listings[0].source_url,
            city="Adresse non renseignée", house_name="__nearby_tests__", category="Véhicules")
        auction.dedup_key = "legacy-missing-city-regression"
        db.commit()
    assert clean_unknown_cities() == 1
    with SessionLocal() as db:
        _, auction = upsert_payload(db, payload, utcnow())
        assert auction.id == auction_id and auction.city == "" and auction.latitude is None
        db.commit()
    assert "adresse-non-renseignee" not in client.get("/villes").text
    assert client.get("/ville/adresse-non-renseignee").status_code == 404
    assert clean_city("ADRESSE NON RENSEIGNÉE") == ""

import json
import re
from datetime import timedelta
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.main import app
from app.database import SessionLocal
from app.ingestion.types import AuctionPayload
from app.ingestion.service import upsert_payload, _status_for
from app.ingestion.connectors import _payload_from_mapping, _html_item_variants
from app.auction_times import has_explicit_time, date_role, day_end
from app.models import Auction
from app.utils import parse_datetime, utcnow


@pytest.fixture
def sales():
    ids = []
    def create(name, date="2099-09-15 14:00", city="Lyon", **kwargs):
        payload = AuctionPayload(source_key="ux-test", source_name="Source test", title=name,
            display_title=name, start_at=parse_datetime(date),
            source_url=f"https://example.fr/{name}", city=city, **kwargs)
        with SessionLocal() as db:
            _, sale = upsert_payload(db, payload, utcnow())
            db.commit()
            ids.append(sale.id)
            return sale.id
    yield create
    with SessionLocal() as db:
        for sale_id in ids:
            sale = db.get(Auction, sale_id)
            if sale:
                db.delete(sale)
        db.commit()


def test_favorites_read_all_pages_no_cache_no_inactive_or_finished(sales, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "settings", replace(main.settings, items_per_page=1))
    with TestClient(app) as client:
        first = sales("UX première")
        second = sales("UX seconde", city="Paris")
        hidden = sales("UX retirée")
        ended = sales("UX terminée")
        with SessionLocal() as db:
            db.get(Auction, hidden).listings[0].is_active = False
            db.get(Auction, ended).status = "finished"
            db.commit()
        result = client.post("/api/favorites", json=[second, first, first, hidden, ended, 999999])
        assert result.status_code == 200
        assert {x["id"] for x in result.json()["items"]} == {first, second}
        assert "no-store" in result.headers["cache-control"]
        assert all("data-favorite-id" in x["html"] for x in result.json()["items"])
        page = client.get("/favoris")
        assert page.status_code == 200 and "noindex" in page.text
        assert "data-favorites-page" in page.text
        assert client.get("/?favoris=1", follow_redirects=False).headers["location"] == "/favoris"
        assert client.post("/api/favorites", json=[]).json()["items"] == []
        assert client.post("/api/favorites", json=[1] * 101).status_code == 422
        assert client.post("/api/favorites", json=[-1]).status_code == 422


def test_unknown_time_is_not_midnight_and_estimated_end_is_not_exported(sales):
    with TestClient(app) as client:
        unknown = sales("UX sans heure", date="2099-09-15", start_time_known=False,
                        end_at=parse_datetime("2099-09-15 08:00"), end_is_estimated=True)
        midnight = sales("UX minuit", date="2099-09-16 00:00", start_time_known=True)
        page = client.get(f"/encheres/{unknown}/ux-sans-heure")
        assert "heure à confirmer" in page.text
        panel = re.search(r'<div class="date-panel">(.*?)</div>', page.text, re.S)[1]
        assert "à 08:00" not in panel and "à 00:00" not in panel
        scripts = re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page.text, re.S)
        event = next(json.loads(s) for s in scripts if '"@type": "Event"' in s)
        assert event["startDate"] == "2099-09-15" and event.get("endDate") is None
        calendar = client.get(f"/calendrier/encheres/{unknown}.ics").text
        assert "DTSTART;VALUE=DATE:20990915" in calendar
        assert "DTEND;VALUE=DATE:20990916" in calendar
        assert "à 00:00" in client.get(f"/encheres/{midnight}/ux-minuit").text
        assert "DTEND:" not in client.get(f"/calendrier/encheres/{midnight}.ics").text
        closing = sales("UX clôture", date="2099-09-16 20:00", date_role="closing")
        closing_page = client.get(f"/encheres/{closing}/ux-cloture").text
        scripts = re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', closing_page, re.S)
        event = next(json.loads(s) for s in scripts if '"@type": "Event"' in s)
        assert "startDate" not in event and event["endDate"].startswith("2099-09-16T18:00")
        assert "SUMMARY:Clôture" in client.get(f"/calendrier/encheres/{closing}.ics").text


def test_time_precision_and_end_of_day_survive_dst():
    assert has_explicit_time("2099-09-15T00:00:00+02:00")
    assert has_explicit_time("17 SEPTEMBRE 2026 14H")
    assert not has_explicit_time("15 septembre 2099")
    assert not has_explicit_time("2099-09-15")
    payload = AuctionPayload(source_key="x", source_name="x", title="x", source_url="https://example.fr",
        start_at=parse_datetime("2026-03-29"), start_time_known=False, end_is_estimated=True)
    assert _status_for(payload, parse_datetime("2026-03-29 20:00")) == "live"
    assert _status_for(payload, parse_datetime("2026-03-30 00:00")) == "finished"
    assert (day_end(payload.start_at) - payload.start_at).total_seconds() < 23 * 3600
    payload.start_at = parse_datetime("2026-09-15 14:00")
    payload.start_time_known = True
    payload.date_role = "closing"
    assert _status_for(payload, parse_datetime("2026-09-15 14:01")) == "finished"
    assert date_role("Vente jusqu’au 15 septembre") == "closing"
    assert date_role("Vente online du 15 septembre") == "date"


def test_mapping_tracks_date_only_and_explicit_end():
    source = {"key": "x", "name": "x", "default_duration_hours": 8}
    fields = {"title": "title", "start_at": "start_at", "end_at": "end_at", "source_url": "url"}
    row = {"title": "Vente", "start_at": "2099-09-15", "url": "https://example.fr/vente"}
    payload = _payload_from_mapping(row, source, fields, row["url"])
    assert not payload.start_time_known and payload.end_is_estimated
    row["start_at"] = "2099-09-15T00:00:00+02:00"
    row["end_at"] = "2099-09-15 15:00"
    payload = _payload_from_mapping(row, source, fields, row["url"])
    assert payload.start_time_known and payload.end_time_known and not payload.end_is_estimated
    row["start_at"] = "15 au 16 septembre 2099"
    variant = _html_item_variants(row, {"date_expansion": "french_range"})[0]
    payload = _payload_from_mapping(variant, source, fields, row["url"])
    assert not payload.start_time_known and not payload.end_time_known and not payload.end_is_estimated


def test_additive_sqlite_migration_preserves_legacy_rows_and_is_repeatable(tmp_path, monkeypatch):
    from app import database
    legacy = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with legacy.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE auctions (id INTEGER PRIMARY KEY, title TEXT)")
        connection.exec_driver_sql("INSERT INTO auctions VALUES (1, 'Vente conservée')")
        connection.exec_driver_sql("CREATE TABLE brocante_events (id INTEGER PRIMARY KEY, title TEXT)")
    monkeypatch.setattr(database, "engine", legacy)
    database.init_db()
    database.init_db()
    with legacy.connect() as connection:
        row = connection.exec_driver_sql("SELECT title, start_time_known, end_is_estimated, date_role FROM auctions").one()
        assert tuple(row) == ("Vente conservée", 0, 1, "date")
        brocante_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(brocante_events)")}
        assert {"description", "schedule_text", "price_text", "website_url"} <= brocante_columns
    legacy.dispose()


def test_sort_is_global_stable_and_persists_in_filters_and_pagination(sales, monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "settings", replace(main.settings, items_per_page=1))
    with TestClient(app) as client:
        older = sales("UX tri ancien", date="2099-09-15", city="Lyon")
        newer = sales("UX tri récent", date="2099-09-16", city="Villeurbanne")
        page = client.get("/?q=UX+tri&sort=newest")
        assert re.search(r'data-auction-id="(\d+)"', page.text)[1] == str(newer)
        assert "sort=newest" in page.text and "hero-compact" in page.text
        assert "Les ventes actives ajoutées le plus récemment." in page.text
        page = client.get("/?q=UX+tri&sort=newest&page=2")
        assert re.search(r'data-auction-id="(\d+)"', page.text)[1] == str(older)
        page = client.get("/?q=UX+tri&near=Lyon&radius=50&sort=distance")
        assert re.search(r'data-auction-id="(\d+)"', page.text)[1] == str(older)
        assert "km à vol d’oiseau" in page.text
        assert "Les ventes les plus proches de votre ville de recherche." in page.text
        assert 'value="date" selected' in client.get("/?sort=distance").text
        assert 'class="hero hero-compact"' not in client.get("/").text
        assert 'class="hero catalog-hero hero-compact"' in client.get("/region/auvergne-rhone-alpes").text

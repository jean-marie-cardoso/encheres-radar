from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.brocantes import _items, _parse_item, _store_snapshot, purge_finished_brocantes
from app.database import SessionLocal
from app.main import app
from app.models import BrocanteEvent, BrocanteListing
from app.utils import PARIS, utcnow


def test_datatourisme_objects_payload_is_read():
    payload = {"objects": [{"uuid": "event-1"}], "meta": {"total": 1}}

    assert _items(payload) == [{"uuid": "event-1"}]


def test_brocante_pages_render_without_api_key():
    with TestClient(app) as client:
        page = client.get("/brocantes")
        assert page.status_code == 200
        assert "Brocantes et vide-greniers" in page.text
        assert "Alimentation DATAtourisme en attente" in page.text
        assert client.get("/brocantes/rss.xml").status_code == 200
        assert "/brocantes" in client.get("/sitemap.xml").text
        assert 'href="/brocantes"' in client.get("/").text


def test_datatourisme_parser_keeps_attribution_and_dates():
    item = {
        "uuid": "event-1", "uri": "https://data.datatourisme.fr/23/event-1",
        "label": {"fr": "Vide-grenier du centre"}, "type": ["GarageSale"],
        "takesPlaceAt": [{"startDate": "2030-06-12", "startTime": "08:00", "endDate": "2030-06-12", "endTime": "18:00"}],
        "isLocatedAt": {"address": {"hasAddressCity": {"label": {"fr": "Lyon"}}, "postalCode": "69002", "streetAddress": "Place centrale"}, "latitude": 45.75, "longitude": 4.84},
        "hasBeenCreatedBy": {"label": {"fr": "Office de tourisme test"}},
        "hasDescription": [{"shortDescription": {"fr": "Une brocante conviviale avec restauration sur place."}}],
        "offers": [{"priceSpecification": [{"hasEligiblePolicy": [{"label": {"fr": "Gratuit"}}]}]}],
        "hasContact": [{"homepage": ["https://example.test/brocante"]}],
        "lastUpdate": "2030-05-01T10:00:00+02:00",
    }
    events = _parse_item(item, "GarageSale")
    assert len(events) == 1
    assert events[0]["event_type"] == "vide-grenier"
    assert events[0]["city"] == "Lyon"
    assert events[0]["producer_name"] == "Office de tourisme test"
    assert events[0]["start_time_known"] is True
    assert events[0]["latitude"] == "45.75"
    assert events[0]["longitude"] == "4.84"
    assert events[0]["description"].startswith("Une brocante conviviale")
    assert events[0]["price_text"] == "Gratuit"
    assert events[0]["website_url"] == "https://example.test/brocante"


def test_recurring_period_uses_next_real_weekday():
    item = {
        "uuid": "recurring-1", "uri": "https://data.datatourisme.fr/13/recurring-1",
        "label": {"fr": "Brocante du mercredi"}, "type": ["BricABrac"],
        "takesPlaceAt": [{
            "startDate": "2030-01-01", "endDate": "2030-12-31",
            "appliesOnDay": [{"key": "Wednesday", "label": {"fr": "Mercredi"}}],
        }],
        "isLocatedAt": {"address": {"hasAddressCity": {"label": {"fr": "Lyon"}}}},
    }

    events = _parse_item(item, "BricABrac", reference_date=date(2030, 6, 10))

    assert len(events) == 1
    assert events[0]["start_at"].astimezone(PARIS).date() == date(2030, 6, 12)
    assert events[0]["end_at"].astimezone(PARIS).date() == date(2030, 6, 12)


def test_snapshot_ignores_duplicate_source_event():
    now = utcnow()
    payload = {
        "external_id": "duplicate-event-test", "title": "Brocante test unique",
        "event_type": "brocante", "start_at": now + timedelta(days=2),
        "end_at": now + timedelta(days=2, hours=8), "start_time_known": True,
        "organizer": "Test", "venue_name": "", "address": "", "postal_code": "69000",
        "city": "Lyon", "region": "Auvergne-Rhône-Alpes", "country": "France",
        "latitude": "45.764", "longitude": "4.8357", "producer_name": "Test",
        "source_updated_at": now, "source_url": "https://example.test/duplicate-event",
    }
    with SessionLocal() as db:
        inserted, updated = _store_snapshot(db, [payload, payload.copy()], now)
        db.commit()
        assert (inserted, updated) == (1, 0)
        listings = list(db.scalars(select(BrocanteListing).where(BrocanteListing.external_id == "duplicate-event-test")))
        assert len(listings) == 1


def test_snapshot_removes_only_stale_listing_from_shared_event():
    now = utcnow()
    payload = {
        "external_id": "current-shared-event", "title": "Brocante partagée",
        "event_type": "brocante", "start_at": now + timedelta(days=2),
        "end_at": now + timedelta(days=2, hours=8), "start_time_known": True,
        "organizer": "Test", "venue_name": "", "address": "", "postal_code": "69000",
        "city": "Lyon", "region": "Auvergne-Rhône-Alpes", "country": "France",
        "latitude": "45.764", "longitude": "4.8357", "producer_name": "Test",
        "source_updated_at": now, "source_url": "https://example.test/current-shared-event",
    }
    with SessionLocal() as db:
        _store_snapshot(db, [payload], now)
        db.commit()
        current = db.scalar(select(BrocanteListing).where(BrocanteListing.external_id == "current-shared-event"))
        db.add(BrocanteListing(
            event_id=current.event_id, source_key="datatourisme-brocantes",
            source_name="DATAtourisme — brocantes et vide-greniers",
            external_id="stale-shared-event", source_url="https://example.test/stale-shared-event",
            is_active=True, first_seen_at=now - timedelta(days=1), last_seen_at=now - timedelta(days=1),
        ))
        db.commit()

        inserted, updated = _store_snapshot(db, [payload], now + timedelta(minutes=1))
        db.commit()

        assert (inserted, updated) == (0, 1)
        assert db.get(BrocanteEvent, current.event_id) is not None
        remaining = list(db.scalars(select(BrocanteListing).where(BrocanteListing.event_id == current.event_id)))
        assert [listing.external_id for listing in remaining] == ["current-shared-event"]


def test_finished_brocantes_are_deleted_not_archived():
    now = utcnow()
    with SessionLocal() as db:
        event = BrocanteEvent(
            dedup_key="finished-brocante-test", title="Ancienne brocante", slug="ancienne-brocante",
            event_type="brocante", start_at=now - timedelta(days=2), end_at=now - timedelta(days=1),
            start_time_known=False, organizer="", venue_name="", address="", postal_code="", city="Lyon",
            region="Auvergne-Rhône-Alpes", country="France", latitude="45.764", longitude="4.8357",
            producer_name="Test", source_updated_at=now - timedelta(days=3), first_seen_at=now - timedelta(days=3),
            last_seen_at=now - timedelta(days=2), created_at=now - timedelta(days=3), updated_at=now - timedelta(days=2),
        )
        db.add(event)
        db.flush()
        db.add(BrocanteListing(event_id=event.id, source_key="test", source_name="Test", external_id="finished-1", source_url="https://example.test/event", is_active=True, first_seen_at=now, last_seen_at=now))
        db.commit()
        assert purge_finished_brocantes(db, now) == 1
        db.commit()
        assert db.get(BrocanteEvent, event.id) is None

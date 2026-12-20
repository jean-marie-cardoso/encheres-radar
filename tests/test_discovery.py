from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.brocantes import _dedup_key, _parse_item, _period_dates, _relevant_event, _store_snapshot
from app.database import SessionLocal, init_db
from app.discovery import quick_date_bounds, quick_search_links
from app.main import app
from app.models import BrocanteEvent, BrocanteListing
from app.utils import PARIS, utcnow


@pytest.fixture(autouse=True, scope="module")
def setup_tables():
    init_db()


@pytest.mark.parametrize("title", ["Médiathèque - Exposition Benoît Stichelbaut", "Fête de la science : Exposition Bivouac des Sciences", "Foire aux manèges de Lille"])
def test_reject_unrelated_supplier_categories(title):
    assert not _relevant_event(title, "Animations pour toute la famille")
    assert _parse_item({"uuid": "a", "uri": "https://example.test/a", "label": title,
                        "type": ["GarageSale"], "takesPlaceAt": [{"startDate": "2030-10-02"}]}, "GarageSale") == []


@pytest.mark.parametrize("title", ["Exposition et brocante", "Bourse aux vêtements Automne/Hiver", "Les Puces du Canal", "Grande braderie de livres", "Bric à brac", "Bourse numismatique", "Vide-dressing", "Foire aux livres", "Bourses aux jouets"])
def test_keep_actual_sales(title):
    assert _relevant_event(title, "")


def test_monthly_recurrence_and_unknown_validity_period():
    period = {"startDate": "2026-01-01", "endDate": "2026-12-31"}
    text = "Tous les derniers dimanches du mois, de 7h à 17h !"
    assert _period_dates(period, date(2026, 10, 2), text) == (date(2026, 10, 25), date(2026, 10, 25))
    assert _period_dates(period, date(2026, 10, 26), text) == (date(2026, 11, 29), date(2026, 11, 29))
    assert _period_dates(period, date(2026, 12, 28), text) is None
    # Never turn the last days of an annual period into a precise occurrence.
    assert _period_dates(period, date(2026, 12, 30)) == (date(2026, 1, 1), date(2026, 12, 31))


def test_weekly_text_and_monthly_rule_take_precedence():
    period = {"startDate": "2026-01-01", "endDate": "2026-12-31", "appliesOnDay": [{"key": "Sunday"}]}
    assert _period_dates(period, date(2026, 10, 2), "Tous les premiers dimanches du mois") == (date(2026, 10, 4), date(2026, 10, 4))
    assert _period_dates(period, date(2026, 10, 5), "Tous les premiers dimanches du mois") == (date(2026, 11, 1), date(2026, 11, 1))
    period.pop("appliesOnDay")
    assert _period_dates(period, date(2026, 10, 2), "Tous les mercredis") == (date(2026, 10, 7), date(2026, 10, 7))


def test_weekend_sunday_and_dst_bounds():
    start, end = quick_date_bounds("weekend", datetime(2026, 10, 4, 12, tzinfo=PARIS))
    assert start.astimezone(PARIS).date() == date(2026, 10, 3)
    assert end.astimezone(PARIS).date() == date(2026, 10, 5)
    start, end = quick_date_bounds("today", datetime(2026, 10, 25, 12, tzinfo=PARIS))
    assert (end - start).total_seconds() == 25 * 3600


def payload(external_id="ux-a", **extra):
    now = utcnow()
    return {"external_id": external_id, "title": "Bourse aux vêtements Automne / Hiver",
            "event_type": "vide-grenier", "start_at": now + timedelta(days=2),
            "end_at": now + timedelta(days=2, hours=8), "start_time_known": True,
            "city": "Saint-Méen-le-Grand", "postal_code": "35290", "address": "Place du centre",
            "producer_name": "Office de tourisme", "organizer": "Office de tourisme", "region": "Bretagne",
            "country": "France", "venue_name": "", "source_updated_at": now,
            "source_url": "https://example.test/" + external_id, **extra}


def test_normalized_duplicate_keeps_two_sources_but_not_other_venues():
    now = utcnow()
    original = payload()
    duplicate = {**original, "external_id": "ux-b", "title": "Bourse aux vêtements Automne/Hiver"}
    distinct = {**original, "external_id": "ux-c", "address": "Autre place"}
    assert _dedup_key(original) == _dedup_key(duplicate)
    assert _dedup_key(original) != _dedup_key(distinct)
    with SessionLocal() as db:
        # Simulate two old fiches with old key format, then a new snapshot.
        for index, value in enumerate((original, duplicate)):
            event = BrocanteEvent(**{k: v for k, v in value.items() if k not in {"external_id", "source_url"}},
                                  dedup_key=f"old-ux-{index}", slug=f"old-ux-{index}",
                                  first_seen_at=now, last_seen_at=now, created_at=now, updated_at=now)
            db.add(event)
            db.flush()
            db.add(BrocanteListing(event_id=event.id, external_id=value["external_id"], source_key="datatourisme-brocantes",
                                  source_name="DATAtourisme", source_url=value["source_url"], first_seen_at=now, last_seen_at=now))
        db.commit()
        _store_snapshot(db, [original, duplicate, distinct], now)
        db.commit()
        listings = list(db.scalars(select(BrocanteListing).where(BrocanteListing.external_id.in_(["ux-a", "ux-b", "ux-c"]))))
        ids = {item.external_id: item.event_id for item in listings}
        assert ids["ux-a"] == ids["ux-b"] != ids["ux-c"]
        _store_snapshot(db, [original, duplicate, distinct], now)
        db.commit()  # A repeated import must not create more events or conflict.


def test_quick_links_preserve_filters_without_old_date_or_pagination():
    links = quick_search_links("/brocantes", {"region": "Bretagne", "page": "8", "day": "2026-01-01", "date": "7"})
    assert "region=Bretagne" in links[0]["url"]
    assert "date=today" in links[0]["url"]
    assert "page=" not in links[0]["url"] and "day=" not in links[0]["url"]


def test_previously_shared_event_splits_when_sources_disagree():
    now = utcnow()
    first = payload("split-a")
    second = {**first, "external_id": "split-b"}
    with SessionLocal() as db:
        _store_snapshot(db, [first, second], now)
        db.commit()
        second["address"] = "Autre salle"
        _store_snapshot(db, [first, second], now)
        db.commit()
        rows = list(db.scalars(select(BrocanteListing).where(BrocanteListing.external_id.in_(["split-a", "split-b"]))))
        assert len({row.event_id for row in rows}) == 2
        assert {row.event.address for row in rows} == {first["address"], second["address"]}


def test_pages_geolocation_and_calendar():
    with TestClient(app) as client:
        for path in ("/", "/brocantes"):
            page = client.get(path)
            assert 'data-locate-me' in page.text
            assert "Ce week-end" in page.text
            assert "geolocation=(self)" in page.headers["permissions-policy"]
        response = client.post("/api/cities/nearest", json={"latitude": 48.8566, "longitude": 2.3522})
        assert response.status_code == 200 and "Paris" in response.json()["label"]
        assert client.post("/api/cities/nearest", json={"latitude": 200, "longitude": 2}).status_code == 422
        assert client.post("/api/cities/nearest", json={"latitude": 0, "longitude": 0}).status_code == 404
        now = utcnow()
        value = payload("calendar-ux", title="Brocante été;\nTitre", start_time_known=False)
        broad = {**value, "external_id": "calendar-broad", "title": "Brocante annuelle", "end_at": now + timedelta(days=100)}
        with SessionLocal() as db:
            _store_snapshot(db, [value, broad], now)
            db.commit()
            for source_id, expected in (("calendar-ux", 200), ("calendar-broad", 409)):
                listing = db.scalar(select(BrocanteListing).where(BrocanteListing.external_id == source_id))
                event = listing.event
                result = client.get(f"/calendrier/brocantes/{event.id}.ics")
                assert result.status_code == expected
                detail = client.get(f"/brocantes/{event.id}/{event.slug}")
                assert "Itinéraire" in detail.text and "data-share-url" in detail.text
                if expected == 200:
                    assert "DTSTART;VALUE=DATE:" in result.text
                    assert "\\;\\nTitre" in result.text
                    assert all(len(line.encode()) <= 75 for line in result.text.splitlines())
                else:
                    assert "Ajouter au calendrier" not in detail.text
                    assert '"@type": "WebPage"' in detail.text
            assert "Brocante annuelle" not in client.get("/brocantes?date=7").text

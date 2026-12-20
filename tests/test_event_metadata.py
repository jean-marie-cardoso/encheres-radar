import json
from datetime import timedelta
from types import SimpleNamespace

from bs4 import BeautifulSoup

from app.event_metadata import organizer_metadata, auction_search_metadata
from app.models import Auction, BrocanteEvent
from app.utils import utcnow
from test_local_improvements import local_site


def test_organizer_url_requires_matching_house_and_active_source():
    listings = [SimpleNamespace(source_key="calendar", is_active=True)]
    source = {"key": "calendar", "url": "https://house.test/calendar", "defaults": {"house_name": "Maison"}}
    assert organizer_metadata("Maison", listings, [source])["url"] == "https://house.test/"
    assert "url" not in organizer_metadata("Autre maison", listings, [source])
    listings[0].is_active = False
    assert "url" not in organizer_metadata("Maison", listings, [source])
    assert organizer_metadata("", listings, [source]) is None


def event_data(client, path):
    response = client.get(path)
    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    return json.loads(soup.select_one('script[type="application/ld+json"]').text), soup


def test_brocante_description_is_visible_and_producer_is_not_organizer(local_site):
    client, factory = local_site
    with factory() as db:
        item = db.get(BrocanteEvent, 1)
        item.organizer = item.producer_name = "Office de tourisme"
        db.commit()
    data, soup = event_data(client, "/brocantes/1/local-0")
    assert data["eventStatus"] == "https://schema.org/EventScheduled"
    assert data["description"] in soup.get_text()
    assert "organizer" not in data
    assert all(key not in data for key in ("offers", "performer", "image"))
    broad, _ = event_data(client, "/brocantes/5/local-4")
    assert broad["@type"] == "WebPage"
    assert "eventStatus" not in broad


def test_auction_never_publishes_estimated_end_or_fabricated_offer(local_site):
    client, factory = local_site
    now = utcnow()
    with factory() as db:
        item = Auction(dedup_key="seo-test", slug="seo-test", title="Vente test", city="Lyon",
                       start_at=now + timedelta(days=2), end_at=now + timedelta(days=2, hours=3),
                       end_is_estimated=True, first_seen_at=now, last_seen_at=now, created_at=now, updated_at=now)
        db.add(item)
        db.commit()
        item_id = item.id
    path = f"/encheres/{item_id}/seo-test"
    data, _ = event_data(client, path)
    assert data["eventStatus"] == "https://schema.org/EventScheduled"
    assert all(key not in data for key in ("endDate", "offers", "performer", "image", "organizer"))
    with factory() as db:
        item = db.get(Auction, item_id)
        item.end_is_estimated = False
        item.end_time_known = False
        db.commit()
    data, _ = event_data(client, path)
    assert len(data["endDate"]) == 10
    with factory() as db:
        item = db.get(Auction, item_id)
        item.date_role = "closing"
        db.commit()
    data, _ = event_data(client, path)
    assert "startDate" not in data
    assert "endDate" in data


def test_separate_brocante_sessions_have_dated_search_titles(local_site):
    client, factory = local_site
    with factory() as db:
        for item_id in (1, 2):
            item = db.get(BrocanteEvent, item_id)
            item.title = "Brocante à Bordeaux"
            item.start_time_known = False
            item.start_at += timedelta(days=item_id)
            item.end_at = item.start_at
        db.commit()
    titles = []
    for item_id in (1, 2):
        response = client.get(f"/brocantes/{item_id}/local-{item_id - 1}")
        soup = BeautifulSoup(response.text, "html.parser")
        titles.append(soup.title.text)
        assert soup.title.text.count("Bordeaux") == 1
        assert "heure à confirmer" in soup.title.text
        assert "heure à confirmer" in soup.select_one('meta[name="description"]')["content"]
        assert soup.select_one('link[rel="canonical"]')["href"].endswith(f"/brocantes/{item_id}/local-{item_id - 1}")
    assert titles[0] != titles[1]
    broad = BeautifulSoup(client.get('/brocantes/5/local-4').text, 'html.parser')
    assert "Jours précis à confirmer" in broad.title.text


def test_closing_date_keeps_its_meaning_in_search_title():
    auction = SimpleNamespace(title="Vente test", start_at=utcnow(), start_time_known=False, date_role="closing")
    assert "Clôture :" in auction_search_metadata(auction)["title"]
    assert "heure à confirmer" in auction_search_metadata(auction)["title"]


def test_local_dates_exclude_uncertain_brocante_periods(local_site):
    client, _factory = local_site
    soup = BeautifulSoup(client.get('/brocantes/region/occitanie').text, 'html.parser')
    links = soup.select('.local-dates a')
    assert len(links) == 1
    assert links[0]['href'] == '/brocantes/4/local-3'

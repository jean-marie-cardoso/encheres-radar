import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from app.brocantes import _clean_text, _description, _schedule, _store_snapshot
from app.ingestion import connectors
from app.ingestion.service import upsert_payload
from app.ingestion.types import AuctionPayload
from app.models import BrocanteEvent
from app.utils import ensure_utc, utcnow
from test_local_improvements import local_site
from test_ingestion import FakeHttpClient


def test_source_html_is_decoded_and_never_shown_or_executed():
    assert _clean_text('&amp;lt;p&amp;gt;L&amp;#39;événement&amp;lt;/p&amp;gt;<script>secret()</script>', 700) == "L'événement"
    assert _clean_text('Prix < 10 € et > 2 €', 700) == 'Prix < 10 € et > 2 €'
    assert _description({'hasDescription': [{'description': {'fr': '<p>Chine et livres.</p>'}}]}) == 'Chine et livres.'
    assert _description({'hasDescription': [{'shortDescription': {'fr': 'Court'}, 'description': {'fr': 'Long'}}]}) == 'Court'


def test_hours_do_not_mix_separate_sessions_or_imply_daily_opening():
    p = {'startDate': '2030-06-12', 'endDate': '2030-06-12', 'startTime': '08:00', 'endTime': '18:00'}
    assert _schedule({}, [p]) == '08:00 à 18:00'
    assert _schedule({}, [{**p, 'endDate': '2030-06-15'}]) == ''


def test_recheck_does_not_change_publication_date_but_real_change_does(local_site):
    _, factory = local_site
    now = utcnow()
    payload = AuctionPayload(source_key='quality', source_name='Quality', title='Vente', start_at=now+timedelta(days=3),
                             source_url='https://example.test/quality', house_name='Test', city='Lyon')
    with factory() as db:
        _, item = upsert_payload(db, payload, now)
        db.commit()
        item_id = item.id
    with factory() as db:
        _, item = upsert_payload(db, payload, now+timedelta(hours=1))
        assert ensure_utc(item.updated_at) == now
        assert ensure_utc(item.last_seen_at) == now+timedelta(hours=1)
        db.commit()
    payload.venue_name = 'Salle centrale'
    with factory() as db:
        _, item = upsert_payload(db, payload, now+timedelta(hours=2))
        assert item.id == item_id
        assert ensure_utc(item.updated_at) == now+timedelta(hours=2)


def test_brocante_recheck_preserves_dates_and_identity(local_site):
    _, factory = local_site
    now = utcnow()
    p = dict(external_id='quality', title='Brocante qualité', event_type='brocante', start_at=now+timedelta(days=2),
             end_at=now+timedelta(days=2,hours=5), city='Lyon', producer_name='Test',
             source_url='https://data.datatourisme.fr/quality')
    with factory() as db:
        _store_snapshot(db, [p], now); db.commit()
    with factory() as db:
        _store_snapshot(db, [p], now+timedelta(hours=1)); db.commit()
        item = db.scalar(select(BrocanteEvent).where(BrocanteEvent.title==p['title']))
        assert ensure_utc(item.updated_at) == now
        item_id = item.id
    with factory() as db:
        _store_snapshot(db, [{**p, 'description': 'Nouvelle information'}], now+timedelta(hours=2)); db.commit()
        item = db.get(BrocanteEvent, item_id)
        assert item.description == 'Nouvelle information'
        assert ensure_utc(item.updated_at) == now+timedelta(hours=2)


def test_rouillac_exhibition_is_not_a_sale(monkeypatch):
    sources = json.loads((Path(__file__).parents[1] / 'config/sources.json').read_text())
    source = next(s for s in sources if s['key']=='rouillac-public-calendar')
    FakeHttpClient.response = SimpleNamespace(text='''<div class="auctiongriditem"><div class="tit"><a href="/fr/auction-1">EXPOSITION PRIVÉE</a></div><div class="dat"><a>30 octobre 2030 à 11h - du 28 au 30 octobre - Paris</a></div></div>
        <div class="auctiongriditem"><div class="tit"><a href="/fr/auction-2">COLLECTION DE LIVRES</a></div><div class="dat"><a>30 octobre 2030 à 14h - Tours</a></div></div>''', url=source['url'])
    monkeypatch.setattr(connectors, 'RespectfulHttpClient', FakeHttpClient)
    items = connectors.html_cards_connector(source)
    assert len(items)==1 and items[0].city=='Tours' and items[0].category=='Collections'


def test_rss_remains_accessible_but_is_not_an_indexable_duplicate(local_site):
    client, _ = local_site
    for path in ('/rss.xml', '/rss.xml?date=weekend', '/brocantes/rss.xml?date=today'):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('application/rss+xml')
        assert response.headers['x-robots-tag'] == 'noindex'
    assert 'noindex' not in client.get('/').headers.get('x-robots-tag', '')


def test_existing_database_gets_fast_active_listing_lookup(local_site, monkeypatch):
    from app import database
    _, factory = local_site
    engine = factory.kw['bind']
    with engine.begin() as connection:
        connection.exec_driver_sql('DROP INDEX ix_brocante_listing_event_active')
    monkeypatch.setattr(database, 'engine', engine)
    database.init_db()
    with engine.connect() as connection:
        plan = connection.exec_driver_sql('EXPLAIN QUERY PLAN SELECT id FROM brocante_events WHERE EXISTS '
            '(SELECT 1 FROM brocante_listings WHERE event_id=brocante_events.id AND is_active=1)').all()
    assert any('ix_brocante_listing_event_active' in str(row) for row in plan)

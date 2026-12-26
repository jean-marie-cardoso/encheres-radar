from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
import json

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.auction_titles import descriptive_auction_title
from app.brocante_local import department_code
from app.brocante_presentation import brocante_dates
from app.database import Base, get_db
from app.ingestion.service import upsert_payload
from app.ingestion.types import AuctionPayload
from app.main import app
from app.models import Auction, BrocanteEvent, BrocanteListing
from app.utils import PARIS, make_dedup_key, utcnow


def event(start, end, known=False, broad=False):
    return SimpleNamespace(start_at=datetime.fromisoformat(start), end_at=datetime.fromisoformat(end) if end else None, start_time_known=known, has_broad_schedule=broad)


@pytest.mark.parametrize('start,end,label', [
    ('2026-10-16T08:00:00+02:00', '2026-10-18T19:00:00+02:00', 'Du 16 au 18 octobre 2026'),
    ('2026-10-30T08:00:00+01:00', '2026-11-02T19:00:00+01:00', 'Du 30 octobre au 2 novembre 2026'),
    ('2026-12-30T08:00:00+01:00', '2027-01-02T19:00:00+01:00', 'Du 30 décembre 2026 au 2 janvier 2027'),
])
def test_short_periods_show_both_dates(start, end, label):
    dates = brocante_dates(event(start, end), datetime.fromisoformat(start) + timedelta(hours=1))
    assert dates == {'label': label, 'status': 'En cours', 'period': True}


def test_period_uses_paris_dates_not_utc_day_boundaries():
    dates = brocante_dates(event('2026-10-17T22:30:00+00:00', '2026-10-18T16:00:00+00:00'), datetime(2026,10,18,10,tzinfo=UTC))
    assert dates['period'] is False
    assert dates['label'] == '18 octobre 2026 · heure à confirmer'
    assert dates['status'] == 'Aujourd’hui'


def test_broad_validity_period_is_not_announced_as_continuously_open():
    dates = brocante_dates(event('2026-01-01T00:00:00+01:00', '2026-12-31T23:59:00+01:00', broad=True))
    assert dates['label'] == 'Jours précis à confirmer'
    assert dates['status'] != 'En cours'


@pytest.mark.parametrize('raw,category,expected', [
    ('Tableaux anciens, argenterie et sculptures', 'Art et mobilier', 'Vente — Tableaux, Sculptures, Argenterie — Lyon'),
    ('Bibliothèque : livres et bandes dessinées', 'Collections', 'Vente — Livres, Bandes dessinées — Lyon'),
    ('Motos et véhicules utilitaires', 'Véhicules', 'Vente — Véhicules utilitaires, Motos — Lyon'),
    ('Une caravane', 'Véhicules', 'Vente — Caravanes — Lyon'),
    ('Garage', 'Immobilier', 'Vente — Garages — Lyon'),
])
def test_titles_use_only_explicit_subjects(raw, category, expected):
    assert descriptive_auction_title(raw, category, 'Lyon', 'Vente — Divers — Lyon') == expected


def test_title_preserves_fallback_and_reference_without_inventing_subjects():
    assert descriptive_auction_title('Vente de rentrée', 'Art et mobilier', 'Lyon', 'Vente — Art et mobilier — Lyon') == 'Vente — Art et mobilier — Lyon'
    assert descriptive_auction_title('Sans tableaux', 'Art et mobilier', 'Lyon', 'Titre neutre') == 'Titre neutre'
    assert descriptive_auction_title('Livres', 'Collections', 'Lyon', 'Vente — Collections n° 42 — Lyon') == 'Vente — Livres n° 42 — Lyon'


@pytest.mark.parametrize('postal,city,code', [('33000','Bordeaux','33'), ('97400','Saint-Denis','974'), ('20000','Ajaccio','2A'), ('20200','Bastia','2B'), ('20','',''), ('99999','Inconnue','')])
def test_department_identification_including_corsica_and_overseas(postal, city, code):
    assert department_code(postal, city) == code


@pytest.fixture
def local_site(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "site.db"}', connect_args={'check_same_thread':False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    def dependency():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = dependency
    now = utcnow()
    with factory() as db:
        for index in range(7):
            gironde = index < 3
            broad = index >= 4
            item = BrocanteEvent(dedup_key=f'local-{index}', title=f'Brocante {"Gironde" if gironde else "Lozère"} {index}', slug=f'local-{index}',
                start_at=now + timedelta(days=2), end_at=now + timedelta(days=22 if broad else 2,hours=5),
                start_time_known=True, postal_code='33000' if gironde else '48000', city='Bordeaux' if gironde else 'Mende',
                region='Nouvelle-Aquitaine' if gironde else 'Occitanie', latitude='44.84' if gironde else '44.52', longitude='-0.58' if gironde else '3.5',
                first_seen_at=now,last_seen_at=now,created_at=now,updated_at=now)
            db.add(item);db.flush()
            db.add(BrocanteListing(event_id=item.id,source_key='local-test',source_name='Test',external_id=str(index),source_url=f'https://example.test/{index}',is_active=True,first_seen_at=now,last_seen_at=now))
        db.commit()
    try:
        with TestClient(app) as client:
            yield client, factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_local_page_filters_real_events_and_has_unique_metadata_and_matching_faq(local_site):
    client, _ = local_site
    page = client.get('/brocantes/departement/gironde')
    assert page.status_code == 200
    soup = BeautifulSoup(page.text,'html.parser')
    assert 'Gironde (33)' in soup.h1.text
    assert len(soup.select('[data-brocante-card]')) == 3
    assert all('Bordeaux' in c.text for c in soup.select('[data-brocante-card]'))
    assert soup.select_one('link[rel=canonical]')['href'] == 'http://testserver/brocantes/departement/gironde'
    assert 'noindex' not in soup.select_one('meta[name=robots]')['content']
    data=json.loads(soup.select_one('script[type="application/ld+json"]').text)
    assert data['@type']=='FAQPage'
    for faq in data['mainEntity']:
        assert faq['name'] in soup.get_text()
        assert faq['acceptedAnswer']['text'] in soup.get_text()
    assert 'Nouvelle-Aquitaine' in client.get('/brocantes/region/nouvelle-aquitaine').text
    assert client.get('/brocantes/region/inconnue').status_code == 404


def test_only_well_covered_local_pages_are_in_sitemap(local_site):
    client, _ = local_site
    sitemap = client.get('/sitemap.xml').text
    assert '/brocantes/departement/gironde' in sitemap
    assert '/brocantes/region/nouvelle-aquitaine' in sitemap
    assert '/brocantes/departement/lozere' not in sitemap
    assert 'noindex' in BeautifulSoup(client.get('/brocantes/departement/lozere').text,'html.parser').select_one('meta[name=robots]')['content']
    assert 'noindex' in BeautifulSoup(client.get('/brocantes/departement/gironde?date=7').text,'html.parser').select_one('meta[name=robots]')['content']


def test_department_filters_survive_pagination_and_feed(local_site):
    client, _ = local_site
    soup = BeautifulSoup(client.get('/brocantes/departement/gironde').text,'html.parser')
    assert soup.select_one('input[name=department]')['value']=='gironde'
    feed = client.get('/brocantes/rss.xml?department=gironde')
    assert feed.status_code == 200
    assert feed.text.count('<item>') == 3
    assert 'Lozère' not in feed.text
    assert client.get('/brocantes?department=inconnu').status_code == 404


def test_catalog_homepages_use_same_component_without_country_suffix(local_site):
    client, _ = local_site
    intros = []
    for path in ['/', '/brocantes']:
        soup = BeautifulSoup(client.get(path).text, 'html.parser')
        assert soup.select_one('.catalog-hero')
        assert 'en france' not in soup.h1.get_text().lower()
        intros.append(soup.select_one('.hero-copy > p').get_text())
        assert len(soup.select('.search-mode-links')) == 1
    assert intros[0] == intros[1]
    assert BeautifulSoup(client.get('/').text, 'html.parser').h1.get_text().strip() == 'Ventes aux enchères'


def test_brocantes_share_auction_hero_and_keep_local_information(local_site):
    client, _ = local_site
    for path in ['/brocantes', '/brocantes/departement/gironde', '/brocantes?type=braderie']:
        soup = BeautifulSoup(client.get(path).text, 'html.parser')
        hero = soup.select_one('section.hero')
        assert hero.select_one('.hero-grid .hero-copy h1')
        assert hero.select_one('.trust-row')
        assert hero.select_one('.hero-stat .hero-stat-total strong')
        assert 'dans cette sélection' in hero.get_text()
        assert soup.select_one('.search-zone .search-mode-links')
        for link in hero.select('.hero-stat-footer a'):
            assert soup.select_one(link['href'])
        assert not soup.select('.brocante-count')
    assert soup.select_one('.search-mode-links [aria-current="page"]')['href'] == '/brocantes'


def test_both_search_forms_keep_secondary_filters_accessible(local_site):
    client, _ = local_site
    for path in ['/', '/brocantes']:
        soup=BeautifulSoup(client.get(path).text,'html.parser')
        form=soup.select_one('form.search-panel')
        assert form.select_one('input[name=near]')
        assert form.select_one('select[name=date]')
        details=form.select_one('details.search-advanced')
        assert not details.has_attr('open')
        assert details.select_one('input[name=q]')
        assert details.select_one('select[name=region]')
        assert details.select_one('select[name=radius]')
        assert details.select_one('select[name=type]')
    filtered=BeautifulSoup(client.get('/?category=Véhicules').text,'html.parser')
    assert filtered.select_one('details.search-advanced').has_attr('open')


def test_enriching_a_title_preserves_dedup_identity_and_old_link_redirect(local_site):
    client, factory = local_site
    now=utcnow()
    payload=AuctionPayload(source_key='title-test',source_name='Test',title='Vente de rentrée',category='Art et mobilier',city='Lyon',house_name='Maison test',start_at=now+timedelta(days=2),end_at=now+timedelta(days=2,hours=3),source_url='https://example.test/title')
    with factory() as db:
        _, original=upsert_payload(db,payload,now);db.commit()
        original_id, original_slug, original_key=original.id,original.slug,original.dedup_key
        payload.title='Tableaux et argenterie'
        action, updated=upsert_payload(db,payload,now);db.commit()
        assert action=='updated'
        assert updated.id==original_id
        assert updated.dedup_key==original_key
        assert updated.dedup_key==make_dedup_key('Vente — Art et mobilier — Lyon',payload.start_at,'Lyon','Maison test')
        assert updated.title=='Vente — Tableaux, Argenterie — Lyon'
        assert db.scalar(select(func.count(Auction.id)))==1
    old=client.get(f'/encheres/{original_id}/{original_slug}',follow_redirects=False)
    assert old.status_code==301
    assert old.headers['location'].startswith(f'/encheres/{original_id}/')


def test_permanent_city_survives_without_any_sale(local_site):
    client, _ = local_site
    for slug in ("montpellier", "lorient", "tours", "lyon", "nice", "belfort", "paris"):
        response = client.get(f"/ville/{slug}")
        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        assert soup.select_one('link[rel="canonical"]')["href"] == f"http://testserver/ville/{slug}"
        assert "noindex" not in soup.select_one('meta[name="robots"]')["content"]
        assert soup.find("a", string="Élargir à 100 km")
        assert "radius=100" in soup.find("a", string="Élargir à 100 km")["href"]
        assert f"/ville/{slug}</loc>" in client.get("/sitemap.xml").text
        assert f'href="/ville/{slug}"' in client.get("/villes").text
    assert client.get("/ville/inconnue").status_code == 404


def test_pagination_canonical_and_out_of_range(local_site, monkeypatch):
    from dataclasses import replace
    import app.main as main_module

    client, _ = local_site
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, items_per_page=1))
    path = "/brocantes/departement/gironde"
    first = client.get(path + "?page=1&date=90", follow_redirects=False)
    assert first.status_code == 301
    assert first.headers["location"] == path + "?date=90"
    response = client.get(path + "?page=2")
    soup = BeautifulSoup(response.text, "html.parser")
    assert soup.select_one('link[rel="canonical"]')["href"] == f"http://testserver{path}?page=2"
    assert "noindex" not in soup.select_one('meta[name="robots"]')["content"]
    assert client.get(path + "?page=9999").status_code == 404
    assert client.get("/?page=9999").status_code == 404


@pytest.mark.parametrize('count', [0, 1, 2, 3])
@pytest.mark.parametrize('path,region', [
    ('/ville/paris', 'Île-de-France'),
    ('/ville/creteil', 'Île-de-France'),
    ('/region/bourgogne-franche-comte', 'Bourgogne-Franche-Comté'),
    ('/region/provence-alpes-cote-d-azur', 'Provence-Alpes-Côte d’Azur'),
    ('/categorie/collections', 'Île-de-France'),
])
def test_auction_landing_indexing_matches_active_inventory(local_site, count, path, region):
    client, factory = local_site
    now = utcnow()
    with factory() as db:
        for index in range(max(count, 1)):
            _, auction = upsert_payload(db, AuctionPayload(
                source_key='seo-test', source_name='Test',
                title='Vente de collections', category='Collections', city='Créteil' if path == '/ville/creteil' else 'Paris',
                region=region, house_name='Maison test',
                start_at=now + timedelta(days=index + 2),
                source_url=f'https://example.test/seo/{index}', external_id=str(index),
            ), now)
            if count == 0:
                for listing in auction.listings:
                    listing.is_active = False
        db.commit()
    response = client.get(path)
    assert response.status_code == 200
    soup = BeautifulSoup(response.text, 'html.parser')
    expected = 'http://testserver' + path
    assert soup.select_one('link[rel="canonical"]')['href'] == expected
    indexable = count > 0 or path == '/ville/paris'
    assert ('noindex' not in soup.select_one('meta[name="robots"]')['content']) == indexable
    assert 'noindex' not in response.headers.get('x-robots-tag', '')
    sitemap = client.get('/sitemap.xml').text
    assert (f'<loc>{expected}</loc>' in sitemap) == indexable
    if count:
        assert 'Questions sur les ventes' in response.text or 'Questions fréquentes' in response.text
    filtered = client.get(path + '?sort=date')
    filtered_soup = BeautifulSoup(filtered.text, 'html.parser')
    assert 'noindex' in filtered_soup.select_one('meta[name="robots"]')['content']
    assert filtered_soup.select_one('link[rel="canonical"]')['href'] == expected
    assert expected + '?sort=' not in sitemap
    if not path.startswith('/ville/'):
        assert (f'<loc>http://testserver/observatoire{path}</loc>' in sitemap) == (count >= 3)


def test_empty_editorial_pages_survive_purge_and_unknown_paths_stay_missing(local_site):
    client, _ = local_site
    guide = client.get("/guides/vente-judiciaire-ou-volontaire")
    assert 'href="/categorie/ventes-judiciaires"' in guide.text
    sitemap = client.get("/sitemap.xml").text
    for route in ["/categorie/ventes-judiciaires", "/region/normandie"]:
        response = client.get(route)
        assert response.status_code == 200
        assert "Aucune vente référencée" in response.text
        soup = BeautifulSoup(response.text, "html.parser")
        assert "noindex" in soup.select_one('meta[name=robots]')["content"]
        assert soup.select_one("link[rel=canonical]")["href"] == "http://testserver" + route
        assert route + "</loc>" not in sitemap
        assert client.get(route + "?page=2").status_code == 404
    for route in ["/categorie/inconnue", "/region/inconnue", "/encheres/10080/ancienne",
                  "/brocantes/3815/ancienne"]:
        response = client.get(route, follow_redirects=False)
        assert response.status_code == 404
        soup = BeautifulSoup(response.text, "html.parser")
        assert "noindex" in soup.select_one('meta[name=robots]')["content"]
        assert soup.select_one(".not-found a")["href"] == ("/brocantes" if route.startswith("/brocantes/") else "/")

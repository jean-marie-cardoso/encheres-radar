from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingestion import connectors
from app.ingestion.service import (
    IngestionBusyError,
    _status_for,
    deactivate_disabled_source_listings,
    delete_finished_auctions,
    ingestion_lock,
    load_sources,
    run_source,
    upsert_payload,
)
from app.ingestion.types import AuctionPayload
from app.ingestion.validation import extract_explicit_url_dates, validate_payload_source_date
from app.database import SessionLocal
from app.models import Auction, SourceValidationIssue
from app.utils import parse_datetime, to_paris, utcnow


class FakeHttpClient:
    response = None

    def __init__(self, _source: dict) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def get(self, _url: str, **_kwargs):
        assert self.response is not None
        return self.response


def test_csv_connector_maps_partner_feed(monkeypatch):
    body = (
        "id;titre;date_debut;date_fin;ville;url\n"
        "42;Vente de véhicules;20/08/2026 10:00;20/08/2026 14:00;Lyon;/ventes/42\n"
    ).encode("utf-8")
    FakeHttpClient.response = SimpleNamespace(
        content=body,
        encoding="utf-8",
        url="https://data.example/auctions.csv",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "partner-csv",
        "name": "Partenaire CSV",
        "url": "https://data.example/auctions.csv",
        "delimiter": ";",
        "mapping": {
            "external_id": "id",
            "title": "titre",
            "start_at": "date_debut",
            "end_at": "date_fin",
            "city": "ville",
            "source_url": "url",
        },
    }
    items = connectors.csv_connector(source)
    assert len(items) == 1
    assert items[0].external_id == "42"
    assert items[0].city == "Lyon"
    assert items[0].source_url == "https://data.example/ventes/42"
    assert items[0].end_at is not None


def test_rss_requires_real_event_date_by_default(monkeypatch):
    feed = b"""<?xml version='1.0'?>
    <rss><channel><item>
      <title>Vente publiee aujourd'hui</title>
      <link>https://example.fr/vente/1</link>
      <pubDate>16 Aug 2026 10:00:00 +0200</pubDate>
    </item></channel></rss>"""
    FakeHttpClient.response = SimpleNamespace(content=feed, url="https://example.fr/feed.xml")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "partner-rss",
        "name": "Partenaire RSS",
        "url": "https://example.fr/feed.xml",
        "defaults": {"auction_type": "online"},
    }
    assert connectors.rss_connector(source) == []
    source["use_publication_date_as_start"] = True
    assert len(connectors.rss_connector(source)) == 1


def test_stock_encheres_reads_only_official_future_dates(monkeypatch):
    FakeHttpClient.response = SimpleNamespace(
        text="""
        <section id="prochaines-ventes"><div class="wrapper-icons">
          <div class="wrapper-icon"><div class="wrapper-icon-desc">
            <p>Prochaine vente Live</p><p>Vendredi 4 Septembre 2026 à 19h30</p>
          </div></div>
          <div class="wrapper-icon"><div class="wrapper-icon-desc">
            <p>Prochaine vente Online</p>
            <p>Du Vendredi 31 Juillet au Dimanche 30 Aout 14 Heures</p>
          </div></div>
        </div></section>
        """,
        url="https://stock-encheres.fr/",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    monkeypatch.setattr(connectors, "utcnow", lambda: parse_datetime("2026-08-16 12:00"))
    source = {
        "key": "stock-encheres-public-calendar",
        "name": "Stock Enchères — calendrier officiel",
        "url": "https://stock-encheres.fr/",
        "default_duration_hours": 6,
        "defaults": {
            "category": "Matériel professionnel", "house_name": "Stock Enchères",
            "postal_code": "69700", "city": "Givors", "country": "France",
        },
    }

    items = connectors.stock_encheres_calendar_connector(source)

    assert len(items) == 2
    live = next(item for item in items if "live" in item.external_id)
    online = next(item for item in items if "online" in item.external_id)
    assert to_paris(live.start_at).strftime("%Y-%m-%d %H:%M") == "2026-09-04 19:30"
    assert to_paris(online.start_at).strftime("%Y-%m-%d %H:%M") == "2026-08-30 14:00"
    assert {item.source_url for item in items} == {
        "https://stock-encheres.fr/?vente=live#prochaines-ventes",
        "https://stock-encheres.fr/?vente=online#prochaines-ventes",
    }
    assert all(not item.image_url and not item.summary and not item.catalog_url for item in items)


def test_ave_reads_future_sales_without_catalog_content(monkeypatch):
    FakeHttpClient.response = SimpleNamespace(
        text="""
        <section id="siteContainer" class="row"><div class="eight columns">
          <div class="row"><div class="three columns"><a href="/fr/catalogue/740/vente-orange">Catalogue</a></div>
            <div class="nine columns"><h4 class="calendar-date">MARDI 1 SEPTEMBRE 2026 à 11:00</h4>
              <h5>VENTE ONLINE DE MATÉRIEL PROFESSIONNEL</h5><p>ORANGE - 61 RUE DES ARCHIVES - 75003 PARIS</p>
            </div></div>
          <div class="row"><div class="three columns"><a href="/fr/catalogue/741/vente-musique">Catalogue</a></div>
            <div class="nine columns"><h4 class="calendar-date">MARDI 29 SEPTEMBRE 2026 à 11:00</h4>
              <h5>VENTE ONLINE D'INSTRUMENTS DE MUSIQUE</h5><p>DAMICO STORE - 501 RUE FOURNY - 78530 BUC</p>
            </div></div>
        </div></section>
        """,
        url="https://www.ave.fr/",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "ave-public-calendar", "name": "AVE — calendrier officiel",
        "url": "https://www.ave.fr/", "default_duration_hours": 6,
        "defaults": {"house_name": "AVE", "country": "France"},
    }

    items = connectors.ave_calendar_connector(source)

    assert len(items) == 2
    assert items[0].external_id == "740"
    assert items[0].city == "Paris" and items[0].postal_code == "75003"
    assert items[1].city == "Buc" and items[1].category == "Collections"
    assert all(item.source_url.startswith("https://www.ave.fr/fr/catalogue/") for item in items)
    assert all(not item.image_url and not item.summary and not item.catalog_url for item in items)


def test_graves_reads_only_upcoming_minimal_sales(monkeypatch):
    FakeHttpClient.response = SimpleNamespace(
        text="""
        <main><div class="elementor-widget-loop-grid"><div class="elementor-loop-container">
          <div class="e-loop-item e-loop-item-1"><h3><a href="/vente-passee/">
            DIMANCHE 16 AOUT 2026 à 20H00 VENTE DE VINS UNIQUEMENT ONLINE
          </a></h3></div>
          <div class="e-loop-item e-loop-item-73713"><h3><a href="/vente-langon/">
            DIMANCHE 30 AOUT 2026 A 15H 00 VENTE CARITATIVE DE GRANDS VINS Organisation KIWANIS LANGON
          </a></h3></div>
          <div class="e-loop-item e-loop-item-74143"><h3><a href="/vente-timbres/">
            LUNDI 31 AOUT 2026 à partir de 20H00 CLOTURE UNIQUEMENT ONLINE DE TIMBRES ET PHILATELIE
          </a></h3></div>
          <div class="e-loop-item e-loop-item-73952"><h3><a href="/vente-le-pizou/">
            JEUDI 10 SEPTEMBRE 2026 à 14H30 SUITE A LIQUIDATION JUDICIAIRE LIEU de VENTE : Le Pizou (24700)
          </a></h3></div>
        </div></div></main>
        """,
        url="https://www.ventes-encheres.com/",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    monkeypatch.setattr(connectors, "utcnow", lambda: parse_datetime("2026-08-17 10:00"))
    source = {
        "key": "graves-public-calendar", "name": "Hôtel des Ventes des Graves",
        "url": "https://www.ventes-encheres.com/", "default_duration_hours": 6,
        "use_calendar_url_for_source_link": True,
        "defaults": {
            "house_name": "Hôtel des Ventes des Graves", "postal_code": "33640",
            "city": "Portets", "country": "France",
        },
    }

    items = connectors.graves_calendar_connector(source)

    assert len(items) == 3
    assert {item.external_id for item in items} == {"73713", "74143", "73952"}
    assert all(item.dedup_hint == item.external_id for item in items)
    assert {item.display_title for item in items} == {
        "Vente — Vins et spiritueux n° 73713 — Langon",
        "Vente — Collections n° 74143 — Portets",
        "Vente — Matériel professionnel n° 73952 — Le Pizou",
    }
    langon = next(item for item in items if item.city == "Langon")
    online = next(item for item in items if item.external_id == "74143")
    le_pizou = next(item for item in items if item.city == "Le Pizou")
    assert langon.category == "Vins et spiritueux" and langon.auction_type == "physical"
    assert online.city == "Portets" and online.auction_type == "online"
    assert le_pizou.postal_code == "24700" and le_pizou.category == "Matériel professionnel"
    assert {item.source_url for item in items} == {
        "https://www.ventes-encheres.com/#vente-73713",
        "https://www.ventes-encheres.com/#vente-74143",
        "https://www.ventes-encheres.com/#vente-73952",
    }
    assert all(not item.image_url and not item.summary and not item.catalog_url for item in items)


def test_source_url_date_validation_detects_real_mismatch():
    payload = AuctionPayload(
        source_key="ave", source_name="AVE", title="Vente",
        start_at=parse_datetime("1 septembre 2026 11:00"),
        source_url="https://example.fr/vente-jusquau-24-aout-2026",
    )
    assert extract_explicit_url_dates(payload.source_url) == {to_paris(parse_datetime("24 août 2026")).date()}
    issue = validate_payload_source_date(payload, {})
    assert issue is not None
    assert issue.code == "source_url_date_mismatch"
    assert "8 jours" in issue.message


def test_source_url_date_validation_accepts_same_local_day():
    payload = AuctionPayload(
        source_key="source", source_name="Source", title="Vente",
        start_at=parse_datetime("17 septembre 2026 00:00"),
        source_url="https://example.fr/ventes#date-17-septembre-2026",
    )
    assert validate_payload_source_date(payload, {}) is None


def test_source_url_date_validation_allows_verified_recycled_slug_policy():
    payload = AuctionPayload(
        source_key="ave", source_name="AVE", title="Vente",
        start_at=parse_datetime("1 septembre 2026 11:00"),
        source_url="https://example.fr/vente-jusquau-24-aout-2026",
    )
    assert validate_payload_source_date(payload, {"source_url_date_policy": "ignore"}) is None


def test_run_source_blocks_mismatched_url_and_records_issue(monkeypatch):
    payload = AuctionPayload(
        source_key="dated-source", source_name="Source datée", title="Vente",
        external_id="740", city="Paris",
        start_at=parse_datetime("1 septembre 2026 11:00"),
        source_url="https://example.fr/vente-jusquau-24-aout-2026",
    )
    monkeypatch.setattr("app.ingestion.service.run_connector", lambda _source: [payload])
    result = run_source({
        "key": "dated-source", "name": "Source datée", "connector": "json_api",
        "enabled": True, "rights_basis": "official_api", "complete_snapshot": True,
    })
    assert result["status"] == "success"
    assert result["fetched"] == 1 and result["rejected"] == 1
    with SessionLocal() as db:
        issue = db.query(SourceValidationIssue).filter_by(source_key="dated-source").one()
        assert issue.is_active is True
        assert issue.external_id == "740"
        assert db.query(Auction).filter_by(city="Paris", house_name="").count() == 0


def test_enabled_source_secrets_are_expanded(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PARTNER_TEST_TOKEN", "secret-value")
    path = tmp_path / "sources.json"
    path.write_text(json.dumps([
        {
            "key": "partner",
            "name": "Partenaire",
            "connector": "json_api",
            "enabled": True,
            "headers": {"Authorization": "Bearer ${PARTNER_TEST_TOKEN}"},
        },
        {
            "key": "disabled-example",
            "name": "Exemple",
            "connector": "json_api",
            "enabled": False,
            "headers": {"Authorization": "Bearer ${MISSING_BUT_DISABLED}"},
        },
    ]), encoding="utf-8")
    sources = load_sources(path)
    assert sources[0]["headers"]["Authorization"] == "Bearer secret-value"
    assert "${MISSING_BUT_DISABLED}" in sources[1]["headers"]["Authorization"]


def test_ads_only_block_explicitly_prohibited_sources(monkeypatch):
    monkeypatch.setattr(connectors, "get_settings", lambda: SimpleNamespace(ads_enabled=True))
    monkeypatch.setitem(connectors.CONNECTORS, "test", lambda source: [source["key"]])
    base = {"name": "Test", "connector": "test", "rights_basis": "public_metadata"}

    assert connectors.run_connector({**base, "key": "unknown", "commercial_use_status": "unknown"}) == ["unknown"]
    assert connectors.run_connector({**base, "key": "allowed", "commercial_use_status": "allowed"}) == ["allowed"]
    with pytest.raises(PermissionError, match="interdit explicitement"):
        connectors.run_connector({**base, "key": "blocked", "commercial_use_status": "prohibited"})


def test_missing_secret_blocks_enabled_source(tmp_path: Path):
    path = tmp_path / "sources.json"
    path.write_text(json.dumps([{
        "key": "partner",
        "name": "Partenaire",
        "connector": "json_api",
        "enabled": True,
        "headers": {"Authorization": "Bearer ${DEFINITELY_MISSING_TOKEN}"},
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="DEFINITELY_MISSING_TOKEN"):
        load_sources(path)


def test_open_event_is_not_live_forever():
    now = utcnow()
    payload = AuctionPayload(
        source_key="source",
        source_name="Source",
        title="Vente sans fin explicite",
        start_at=now - timedelta(hours=25),
        source_url="https://example.fr/vente",
    )
    assert _status_for(payload, now) == "finished"


def test_finished_auctions_are_deleted_from_database():
    now = utcnow()
    payload = AuctionPayload(
        source_key="cleanup-test",
        source_name="Source de test",
        title="Vente terminée à supprimer",
        start_at=now - timedelta(days=2),
        end_at=now - timedelta(days=1),
        city="Lyon",
        source_url="https://example.fr/vente-terminee-a-supprimer",
    )
    with SessionLocal() as db:
        _, auction = upsert_payload(db, payload, now)
        auction_id = auction.id
        db.commit()
        assert db.get(Auction, auction_id) is not None
        assert delete_finished_auctions(db) >= 1
        assert db.get(Auction, auction_id) is None


def test_auction_without_active_source_is_deleted():
    from app.models import AuctionListing

    now = utcnow()
    payload = AuctionPayload(
        source_key="missing-source", source_name="Source retirée", title="Vente future",
        start_at=now + timedelta(days=10), city="Lyon",
        source_url="https://example.fr/vente-retiree",
    )
    with SessionLocal() as db:
        _, auction = upsert_payload(db, payload, now)
        auction_id = auction.id
        db.flush()
        listing = db.query(AuctionListing).filter_by(auction_id=auction_id).one()
        listing.is_active = False
        db.commit()
        assert delete_finished_auctions(db) >= 1
        assert db.get(Auction, auction_id) is None


def test_dedup_hint_keeps_simultaneous_sales_separate():
    start_at = utcnow() + timedelta(days=10)
    first = AuctionPayload(
        source_key="house", source_name="Maison", title="Vente 1",
        start_at=start_at, source_url="https://example.fr/vente/1",
        category="Collections", house_name="Maison", city="Portets", dedup_hint="1",
    )
    second = AuctionPayload(
        source_key="house", source_name="Maison", title="Vente 2",
        start_at=start_at, source_url="https://example.fr/vente/2",
        category="Collections", house_name="Maison", city="Portets", dedup_hint="2",
    )
    with SessionLocal() as db:
        _, first_auction = upsert_payload(db, first, utcnow())
        _, second_auction = upsert_payload(db, second, utcnow())
        assert first_auction.id != second_auction.id


def test_ingestion_lock_rejects_parallel_run():
    with ingestion_lock():
        with pytest.raises(IngestionBusyError):
            with ingestion_lock():
                pass


def test_html_cards_supports_limited_public_metadata(monkeypatch):
    html = """
    <div class="card-vente-immo">
      <h3 class="fr-card__title"><a href="/ventes/42">Vente aux enchères à Lyon (69)</a></h3>
      <p class="fr-card__detail">25 août 2026</p>
    </div>
    """
    FakeHttpClient.response = SimpleNamespace(
        text=html, url="https://public.example/calendrier"
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "public-calendar", "name": "Calendrier public",
        "url": "https://public.example/calendrier", "item_selector": ".card-vente-immo",
        "fields": {
            "title": ".fr-card__title",
            "start_at": {"selector": ".fr-card__detail", "regex": r"(\d{1,2}\s+août\s+\d{4})"},
            "city": {"selector": ".fr-card__title", "regex": r"à\s+([^()]+)"},
            "source_url": {"selector": "a", "attr": "href", "absolute_url": True},
        },
        "defaults": {"category": "Ventes publiques", "house_name": "Source"},
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 1
    assert items[0].city == "Lyon"
    assert items[0].start_at.year == 2026


def test_rudi_corse_calendar_keeps_only_minimal_sale_metadata(monkeypatch):
    FakeHttpClient.response = SimpleNamespace(
        text="""
        <table class="tab_liste_ventes">
          <tr class="fond_entete_tab"><td><strong>VENTE JUDICIAIRE</strong></td>
            <td><strong>Le vendredi 11 septembre 2026 à 10h00</strong></td></tr>
          <tr><td>Lieu de la vente : SALLE DES VENTES à SARROLA CARCOPINO (20167)
            <p>Description complète à ne pas conserver</p></td></tr>
          <tr><td><a href="detail-ventes-encheres.php?id_vente=168">Détails</a></td></tr>
        </table>
        """,
        url="https://www.rudi-enchere.com/vente-aux-encheres-huissier/ventes-encheres.php",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "rudi-corse-public-calendar", "name": "Rudi Corse",
        "url": FakeHttpClient.response.url, "item_selector": "table.tab_liste_ventes",
        "default_duration_hours": 6,
        "defaults": {"category": "Matériel professionnel", "house_name": "KALLIJURIS", "region": "Corse"},
        "fields": {
            "external_id": {"selector": "a[href*='id_vente=']", "attr": "href", "regex": r"id_vente=(\d+)"},
            "title": ".fond_entete_tab td:first-of-type strong",
            "start_at": ".fond_entete_tab td:nth-of-type(2) strong",
            "postal_code": {"regex": r"\((\d{5})\)"},
            "city": {"regex": r"à\s+([A-ZÀ-ÖØ-Ý][A-ZÀ-ÖØ-Ý'\- ]+)\s+\(\d{5}\)"},
            "source_url": {"selector": "a[href*='id_vente=']", "attr": "href", "absolute_url": True},
        },
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 1
    assert items[0].external_id == "168"
    assert items[0].city == "SARROLA CARCOPINO" and items[0].region == "Corse"
    assert not items[0].summary and not items[0].image_url and not items[0].catalog_url


def test_rouillac_calendar_reads_sales_without_images_or_lots(monkeypatch):
    FakeHttpClient.response = SimpleNamespace(
        text="""
        <div class="auctiongriditem"><div class="tit"><a href="/fr/auction-680-vente">Intérieurs I</a></div>
          <div class="dat"><a href="/fr/auction-680-vente">Jeudi 17 septembre 2026 à 14h - Vendôme</a></div></div>
        <div class="auctiongriditem"><div class="titliv"><a href="/fr/auction-683-vins">GRANDS VINS</a></div>
          <div class="dat"><a href="/fr/auction-683-vins">Lundi 15 février 2027 à 14h - Live sur rouillac.com</a></div></div>
        """,
        url="https://www.rouillac.com/fr/ventes/8-ventes_venir/",
    )
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "rouillac-public-calendar", "name": "Rouillac", "url": FakeHttpClient.response.url,
        "item_selector": ".auctiongriditem", "default_duration_hours": 6,
        "defaults": {"auction_type": "physical", "category": "Art et mobilier", "house_name": "Rouillac"},
        "category_rules": [{"regex": "vin", "category": "Vins et spiritueux"}],
        "fields": {
            "external_id": {"selector": ".tit a, .titliv a", "attr": "href", "regex": r"auction-(\d+)"},
            "title": ".tit a, .titliv a",
            "start_at": {"selector": ".dat a", "regex": r"(\d{1,2}\s+[A-Za-zÀ-ÿ]+\s+\d{4}\s+à\s+\d{1,2}h(?:\d{1,2})?)"},
            "city": {"selector": ".dat a", "regex": r"\s+-\s+(?!(?:Online|Live)\b)(.+)$"},
            "auction_type": ".dat a",
            "source_url": {"selector": ".tit a, .titliv a", "attr": "href", "absolute_url": True},
        },
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 2
    assert items[0].city == "Vendôme" and items[0].external_id == "680"
    assert items[1].city == "" and items[1].auction_type == "online"
    assert items[1].category == "Vins et spiritueux"
    assert all(not item.image_url and not item.summary and not item.catalog_url for item in items)


def test_html_cards_expands_french_dates(monkeypatch):
    html = """
    <div class="calendar"><div class="card">
      <h3><a href="/ventes/42">Vente à Bordeaux</a></h3>
      <p class="date">10 et 30 novembre 2026</p>
    </div></div>
    """
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://public.example/agenda")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "public-calendar", "name": "Calendrier public",
        "url": "https://public.example/agenda", "item_selector": ".card",
        "date_expansion": "french_list",
        "fields": {
            "title": "h3", "start_at": ".date",
            "source_url": {"selector": "a", "attr": "href", "absolute_url": True},
        },
    }
    items = connectors.html_cards_connector(source)
    assert [to_paris(item.start_at).day for item in items] == [10, 30]
    assert len({item.source_url for item in items}) == 2


def test_html_cards_preserves_french_date_range(monkeypatch):
    html = """
    <div class="card">
      <h3><a href="/biens/9">Maison</a></h3>
      <p class="date">15 au 17 septembre 2026</p>
    </div>
    """
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://public.example/agenda")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "public-real-estate", "name": "Immobilier public",
        "url": "https://public.example/agenda", "item_selector": ".card",
        "date_expansion": "french_range",
        "fields": {
            "title": "h3", "start_at": ".date",
            "source_url": {"selector": "a", "attr": "href", "absolute_url": True},
        },
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 1
    assert to_paris(items[0].start_at).day == 15
    assert items[0].end_at is not None and to_paris(items[0].end_at).day == 17


def test_html_cards_combines_fields_filters_cards_and_builds_anchor(monkeypatch):
    html = """
    <div class="event" id="sale-1">
      <h3>Vente de bijoux</h3><p class="date">18 septembre 2026</p>
      <p class="time">Vente à 14 h</p>
    </div>
    <div class="event" id="expertise-1">
      <h3>Journée d'expertise</h3><p class="date">19 septembre 2026</p>
    </div>
    """
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://house.example/calendar")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "house", "name": "Maison", "url": "https://house.example/calendar",
        "item_selector": ".event", "exclude_card_regex": "expertise",
        "category_rules": [{"regex": "bijou", "category": "Bijoux et montres"}],
        "fields": {
            "external_id": {"attr": "id"}, "title": "h3",
            "start_at": {"parts": [".date", ".time"]},
            "source_url": {"attr": "id", "prefix": "#", "absolute_url": True},
        },
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 1
    assert to_paris(items[0].start_at).hour == 14
    assert items[0].category == "Bijoux et montres"
    assert items[0].source_url == "https://house.example/calendar#sale-1"


def test_html_cards_can_build_slugged_source_fragment(monkeypatch):
    html = "<ul><li>vendredi 18 septembre 2026</li></ul>"
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://house.example/calendar")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "house", "name": "Maison", "url": "https://house.example/calendar",
        "item_selector": "li",
        "fields": {
            "start_at": {"regex": r"(.+)", "suffix": " 18:00"},
            "source_url": {
                "regex": r"(.+)", "slugify": True, "prefix": "#vente-", "absolute_url": True,
            },
        },
        "defaults": {"title": "Vente de véhicules", "category": "Véhicules"},
    }
    items = connectors.html_cards_connector(source)
    assert len(items) == 1
    assert items[0].source_url == "https://house.example/calendar#vente-vendredi-18-septembre-2026"


def test_auction_type_detects_hybrid_from_physical_and_online_clues():
    assert connectors._auction_type("En salle Bordeaux Drouot Online") == "hybrid"


def test_html_cards_rolls_yearless_dates_after_they_are_past(monkeypatch):
    html = '<a class="sale-card" href="/vente/1"><span class="date">3 janvier 10:00</span></a>'
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://house.example/agenda")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "house", "name": "Maison", "url": "https://house.example/agenda",
        "item_selector": ".sale-card", "assume_future_year": True,
        "fields": {
            "start_at": ".date",
            "source_url": {"attr": "href", "absolute_url": True},
        },
        "defaults": {"title": "Vente"},
    }
    item = connectors.html_cards_connector(source)[0]
    assert item.start_at > utcnow() - timedelta(days=30)


def test_sectioned_html_dates_reads_places_and_ignores_vague_dates(monkeypatch):
    html = """
    <div class="calendar">
      <h3>Agence de Nantes</h3>
      <ul><li>jeudi 17 septembre 2026 à 14 heures</li></ul>
      <h3>Agence d'Angers</h3>
      <ul><li>Rendez-vous à l'automne 2026</li></ul>
    </div>
    """
    FakeHttpClient.response = SimpleNamespace(text=html, url="https://public.example/sales")
    monkeypatch.setattr(connectors, "RespectfulHttpClient", FakeHttpClient)
    source = {
        "key": "public", "name": "Public", "url": "https://public.example/sales",
        "section_selector": ".calendar", "city_map": {
            "Agence de Nantes": "Nantes", "Agence d'Angers": "Angers",
        },
        "default_duration_hours": 8,
        "defaults": {"house_name": "Crédit Municipal", "category": "Bijoux"},
    }
    items = connectors.sectioned_html_dates_connector(source)
    assert len(items) == 1
    assert items[0].city == "Nantes"
    assert to_paris(items[0].start_at).hour == 14
    assert items[0].source_url.startswith("https://public.example/sales#nantes-")


def test_disabled_source_listings_are_deactivated():
    from app.database import SessionLocal
    from app.models import AuctionListing
    from sqlalchemy import select

    with SessionLocal() as db:
        listing = AuctionListing(
            auction_id=1, source_key="old-source", source_name="Ancienne source",
            source_url="https://example.fr/old", is_active=True,
            first_seen_at=utcnow(), last_seen_at=utcnow(),
        )
        db.add(listing)
        db.commit()
        assert deactivate_disabled_source_listings([
            {"key": "old-source", "enabled": False},
            {"key": "new-source", "enabled": True},
        ], db=db) == 1
        assert db.scalar(select(AuctionListing).where(AuctionListing.id == listing.id)).is_active is False


def test_complete_snapshot_keeps_items_seen_in_same_run(monkeypatch):
    now = utcnow() + timedelta(days=3)
    payload = AuctionPayload(
        source_key="snapshot", source_name="Snapshot", title="Vente",
        start_at=now, source_url="https://example.fr/vente/1",
    )
    monkeypatch.setattr("app.ingestion.service.run_connector", lambda _source: [payload])
    source = {
        "key": "snapshot", "name": "Snapshot", "connector": "json_api",
        "enabled": True, "rights_basis": "official_api", "complete_snapshot": True,
    }
    assert run_source(source)["status"] == "success"
    assert run_source(source)["status"] == "success"
    from app.database import SessionLocal
    from app.models import AuctionListing
    from sqlalchemy import select
    with SessionLocal() as db:
        listing = db.scalar(select(AuctionListing).where(AuctionListing.source_key == "snapshot"))
        assert listing is not None
        assert listing.is_active is True


def test_email_alert_is_sent_once_per_failure_incident(monkeypatch):
    from sqlalchemy import select

    from app import alerting
    from app.models import SourceAlertDelivery, SourceRun

    now = utcnow()
    with SessionLocal() as db:
        created_runs = [
            SourceRun(
                source_key="test-source", source_name="Source de test interne",
                started_at=now + timedelta(seconds=index),
                finished_at=now + timedelta(seconds=index + 1),
                status=status, error_message="Erreur SMTP simulée" if status == "error" else "",
            )
            for index, status in ((1, "success"), (3, "error"), (5, "error"))
        ]
        db.add_all(created_runs)
        db.commit()
        run_ids = [run.id for run in created_runs]

    fake_settings = SimpleNamespace(
        alert_email_enabled=True,
        alert_email_to="alertes@example.fr",
        alert_email_from="Enchères Radar <alertes@example.fr>",
        smtp_host="smtp.example.fr", smtp_port=587,
        smtp_username="", smtp_password="", smtp_security="starttls",
        source_alert_failure_threshold=2,
        base_url="https://example.fr",
    )
    sent_incidents = []
    monkeypatch.setattr(alerting, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(alerting, "_send_email", lambda _settings, incidents: sent_incidents.extend(incidents))

    try:
        first = alerting.send_source_alert_notifications()
        second = alerting.send_source_alert_notifications()
        assert first == {"status": "sent", "sent": 1}
        assert second == {"status": "no_new_alert", "sent": 0}
        assert len(sent_incidents) == 1
        with SessionLocal() as db:
            deliveries = db.scalars(select(SourceAlertDelivery).where(
                SourceAlertDelivery.source_key == "test-source"
            )).all()
            assert len(deliveries) == 1
    finally:
        with SessionLocal() as db:
            for delivery in db.scalars(select(SourceAlertDelivery).where(
                SourceAlertDelivery.source_key == "test-source"
            )).all():
                db.delete(delivery)
            for run_id in run_ids:
                run = db.get(SourceRun, run_id)
                if run:
                    db.delete(run)
            db.commit()

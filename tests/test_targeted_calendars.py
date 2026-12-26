from types import SimpleNamespace

import pytest

from app.ingestion import targeted_calendars as calendars
from app.utils import to_paris


def mock_page(monkeypatch, html, url):
    class Client:
        def __init__(self, source):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, requested):
            assert requested == url  # Never fetch images, lots, catalogue or PDF.
            return SimpleNamespace(text=html, url=url)
    monkeypatch.setattr(calendars, "RespectfulHttpClient", Client)
    return {"key": "test", "name": "Test", "url": url}


def test_idfacto_uses_professional_session_not_recycled_image_link(monkeypatch):
    html = """<div class="comp-md76ypbm wixui-repeater__item" id="pro-session">
      <div id="comp-md76ypc7__date">17 SEPTEMBRE 2099 14H</div>
      <div id="comp-md76ypcb1__heading"><p>Matériel professionnel</p><p>ROQUEFORT (40)</p></div>
      <a href="https://example.fr/lot-old"><img alt="lot ancien"></a>
      <a href="https://example.fr/materiels-btp-999">CATALOGUE</a></div>
      <div class="wixui-repeater__item"><p>Peintures</p></div>"""
    source = mock_page(monkeypatch, html, "https://www.idfacto-encheres.fr/")
    result = calendars.idfacto_professional_calendar(source)
    assert len(result) == 1
    sale = result[0]
    assert sale.category == "Matériel professionnel" and sale.city == "Roquefort"
    assert sale.postal_code == "40120"
    assert sale.source_url == source["url"] + "#pro-session"
    assert sale.start_time_known and sale.end_is_estimated
    assert to_paris(sale.start_at).hour == 14
    assert not sale.image_url and not sale.catalog_url and not sale.summary


def test_idfacto_keeps_sale_of_complete_garage_contents(monkeypatch):
    html = """<div class="comp-md76ypbm wixui-repeater__item" id="garage-session">
      <div id="comp-md76ypc7__date">30 SEPTEMBRE 2099 14H</div>
      <div id="comp-md76ypcb1__heading"><p>VENTE JUDICIAIRE</p><p>ENTIER CONTENU D'UN GARAGE</p><p>PARIS (75)</p></div>
      <a href="https://example.fr/vente-judiciaire-entier-contenu-dun-garage">CATALOGUE</a></div>"""
    source = mock_page(monkeypatch, html, "https://www.idfacto-encheres.fr/")

    result = calendars.idfacto_professional_calendar(source)

    assert len(result) == 1
    assert result[0].category == "Matériel professionnel"
    assert result[0].city == "Paris"


def test_arras_uses_month_heading_year_and_ignores_old_or_ambiguous_dates(monkeypatch):
    html = """<div class="et_pb_row"><h3>Septembre 2099</h3>
      <div class="et_pb_text_inner"><p>le jeudi 17 septembre à 14h :<br>Maison<br>Commune de AVION</p>
      <p><a href="/avis.pdf">Télécharger la fiche</a></p></div>
      <div class="et_pb_text_inner"><p>le jeudi 18 octobre à 14h : Maison</p>
      <p><a href="/wrong-month.pdf">Télécharger</a></p></div></div>
      <div class="et_pb_row"><h3>Janvier 2020</h3><div class="et_pb_text_inner">
      <p>le jeudi 17 janvier à 14h : Maison</p><a href="/old.pdf">Fiche</a></div></div>"""
    source = mock_page(monkeypatch, html, "https://avocatsarras.com/adjudications/")
    result = calendars.arras_judicial_calendar(source)
    assert len(result) == 1
    sale = result[0]
    assert sale.category == "Immobilier" and sale.city == "Arras"
    assert "bien à Avion" in sale.display_title
    assert to_paris(sale.start_at).isoformat().startswith("2099-09-17T14:00")
    assert sale.source_url == "https://avocatsarras.com/avis.pdf"
    assert sale.date_role == "start" and sale.end_is_estimated


@pytest.mark.parametrize("connector", [calendars.idfacto_professional_calendar, calendars.arras_judicial_calendar])
def test_missing_calendar_fails_instead_of_empty_success(monkeypatch, connector):
    source = mock_page(monkeypatch, "<html>Maintenance</html>", "https://example.fr/")
    with pytest.raises(ValueError, match="introuvable"):
        connector(source)


def test_arras_accepts_readable_calendar_with_only_finished_sales(monkeypatch):
    html = '''<div class="et_pb_row"><h3>Novembre 2020</h3>
      <div class="et_pb_text_inner"><p>le jeudi 19 novembre à 14h : Maison</p>
      <a href="/old.pdf">Fiche</a></div></div>'''
    source = mock_page(monkeypatch, html, "https://example.fr/")
    assert calendars.arras_judicial_calendar(source) == []


@pytest.mark.parametrize("html", [
    '<div class="et_pb_row"><h3>Informations</h3><p>Maintenance</p></div>',
    '<div class="et_pb_row"><h3>Novembre 2099</h3><p>Date illisible</p></div>',
    '<div class="et_pb_row"><h3>Novembre 2099</h3><p>le jeudi 19 novembre à 14h : Maison</p></div>',
])
def test_arras_does_not_mistake_broken_calendar_for_finished_sales(monkeypatch, html):
    source = mock_page(monkeypatch, html, "https://example.fr/")
    with pytest.raises(ValueError, match="structure à vérifier"):
        calendars.arras_judicial_calendar(source)


def test_arras_empty_layout_requires_intact_intro_and_no_notice(monkeypatch):
    empty = """<div class="et_pb_row"><h1>Les Adjudications / Ventes aux enchères</h1></div>
    <div class="et_pb_row"><h2>Les ventes à Arras</h2>
    <p>Vous trouverez ci-dessous la liste des biens faisant actuellement l’objet de ventes sur adjudications.</p></div>
    <div class="et_pb_row"><h2>Qu’est-ce que c’est ?</h2></div>
    <div class="et_pb_row">Faut-il un avocat pour cette procédure ?</div>
    <div class="et_pb_row"><h3>POUR PLUS D’INFORMATIONS, CONSULTEZ VOTRE AVOCAT.</h3></div>"""
    url = "https://avocatsarras.com/adjudications/"
    assert calendars.arras_judicial_calendar(mock_page(monkeypatch, empty, url)) == []
    for html in (empty + '<a href="/avis.PDF?v=2">Avis</a>',
                 empty.replace("Qu’est-ce que c’est ?", "Maintenance"),
                 empty + '<div class="et_pb_row">Adjudication le 12 janvier 2030</div>'):
        with pytest.raises(ValueError):
            calendars.arras_judicial_calendar(mock_page(monkeypatch, html, url))


def calendar_config(key):
    import json
    from pathlib import Path
    config = Path(__file__).resolve().parents[1] / "config" / "sources.json"
    return next(s for s in json.loads(config.read_text(encoding="utf-8")) if s["key"] == key)


def test_arqana_current_cards_dates_and_official_link(monkeypatch):
    from app.ingestion.connectors import html_cards_connector, RespectfulHttpClient

    source = calendar_config("arqana-public-calendar")
    html = """<div class="border-block-stroke">
      <span class="iconify i-arqana:map-pin"></span><span>Saint Cloud</span>
      <p class="uppercase">Vente d’été</p>
      <span class="iconify i-arqana:calendar"></span><span>Du 29 juin au 1er juillet 2030</span>
      <a href="https://example.test/">Inscriptions</a>
      <a href="/fr/ventes/abcd?tab=overview">Présentation</a></div>"""
    monkeypatch.setattr(RespectfulHttpClient, "get", lambda self, url: SimpleNamespace(text=html, url=url))
    sale, = html_cards_connector(source)
    assert sale.city == "Saint-Cloud" and sale.external_id == "abcd"
    assert sale.source_url == "https://www.arqana.com/fr/ventes/abcd?tab=overview"
    assert to_paris(sale.start_at).date().isoformat() == "2030-06-29"
    assert to_paris(sale.end_at).date().isoformat() == "2030-07-01"
    html = html.replace("Saint Cloud", "Online").replace("Vente d’été", "Vente Online")
    sale, = html_cards_connector(source)
    assert sale.auction_type == "online" and not sale.city
    html = html.replace("/fr/ventes/", "/autre/")
    with pytest.raises(ValueError, match="incomplète"):
        html_cards_connector(source)


def test_ivoire_repeated_page_preserves_distinct_sales(monkeypatch):
    from app.ingestion.connectors import html_cards_connector, RespectfulHttpClient

    source = calendar_config("ivoire-france-public-calendar")
    card = """<div class="auctionitem"><div class="txt"><a href="/auction-1">Voir</a>
      <h3>Mobilier</h3><span class="date">16 février 2030</span>
      <span class="mainplace">Nantes</span></div></div>"""
    pages = [card, card.replace("auction-1", "auction-2")]
    pages.append(pages[-1])
    monkeypatch.setattr(RespectfulHttpClient, "get",
                        lambda self, url: SimpleNamespace(text=pages[int(url[-1])-1], url=url))
    assert [s.external_id for s in html_cards_connector(source)] == ["/auction-1", "/auction-2"]
    pages[-1] = pages[-1].replace("16 février", "18 février")
    with pytest.raises(ValueError, match="même URL"):
        html_cards_connector(source)

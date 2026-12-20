import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingestion import connectors
from app.utils import parse_datetime, to_paris


SOURCES = {s["key"]: s for s in json.loads((Path(__file__).parents[1] / "config/sources.json").read_text())}


class CalendarHttp:
    responses = {}
    calls = []

    def __init__(self, _source):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def get(self, url):
        self.calls.append(url)
        return SimpleNamespace(url=url, text=self.responses[url])


def vpauto_card(sale="A", city="Nantes", mode="Salle et Live", date="lun. 07 sept.", hour="09:00"):
    return f'''<div class="prochaine-vente"><h2><span class="color07">{date}</span><span class="color15">{city}</span></h2>
    <div class="bt-horaires"><span class="titre01">{hour}</span></div>
    <a class="lien-voir-vente" href="/rechercher/vente/{sale}">Voir</a>
    <div class="sale-block-icon-and-type"><img alt="{mode}"></div></div>'''


def test_vpauto_uses_full_explicit_sale_date_and_not_vehicle_lots(monkeypatch):
    source = SOURCES["vpauto-public-calendar"]
    CalendarHttp.calls = []
    CalendarHttp.responses = {
        source["url"]: vpauto_card() * 2 + vpauto_card("B", "Marseille", "Online et Live") + vpauto_card("old", date="sam. 05 sept.", hour=""),
        "https://www.vpauto.fr/rechercher/vente/A": '<span class="btn11">Nantes 07/09/2026<a href="/recherche/supprimer/sale"></a></span><h2>Lot non conservé</h2>',
        "https://www.vpauto.fr/rechercher/vente/B": '<span class="btn11">Marseille 07/09/2026<a href="/recherche/supprimer/sale"></a></span>',
    }
    monkeypatch.setattr(connectors, "RespectfulHttpClient", CalendarHttp)
    monkeypatch.setattr(connectors, "utcnow", lambda: parse_datetime("2026-09-06 10:00"))
    rows = connectors.run_connector(source)
    assert len(rows) == 2 and len(CalendarHttp.calls) == 3
    assert rows[0].auction_type == "hybrid" and rows[1].auction_type == "online"
    assert to_paris(rows[0].start_at).isoformat() == "2026-09-07T09:00:00+02:00"
    assert rows[0].category == "Véhicules" and rows[0].house_name == "VPauto"
    assert not rows[0].summary and not rows[0].image_url and rows[0].lots_count is None
    CalendarHttp.responses["https://www.vpauto.fr/rechercher/vente/A"] = '<span class="btn11">Nantes 01/09/2018<a href="/recherche/supprimer/sale"></a></span>'
    with pytest.raises(ValueError, match="incohérente"):
        connectors.run_connector(source)
    CalendarHttp.responses["https://www.vpauto.fr/rechercher/vente/A"] = '<h2>Date absente</h2>'
    with pytest.raises(ValueError, match="non vérifiable"):
        connectors.run_connector(source)


def test_occitanes_reads_session_date_not_excerpt_or_lots(monkeypatch):
    source = SOURCES["occitanes-public-calendar"]
    CalendarHttp.responses = {source["url"]: '''<div class="elementor type-ventes post-123">
      <h2><a href="/ventes/seance/">Vente courante</a></h2>
      <p>Exposition le 15/09/2026 à 14:00, description non conservée.</p>
      <div class="elementor-icon-box-wrapper"><i class="fa-clock"></i><p class="elementor-icon-box-description">16/09/2026 - 10:00</p></div>
      <div class="elementor-icon-box-wrapper"><i class="fa-map-marker-alt"></i><p class="elementor-icon-box-description">8 Place Marcel Lenoir, 82000 MONTAUBAN</p></div>
      <img src="/photo.jpg"></div><article><h2>Lot individuel</h2></article>'''}
    monkeypatch.setattr(connectors, "RespectfulHttpClient", CalendarHttp)
    rows = connectors.run_connector(source)
    assert len(rows) == 1
    row = rows[0]
    assert to_paris(row.start_at).isoformat() == "2026-09-16T10:00:00+02:00"
    assert row.city == "MONTAUBAN" and row.postal_code == "82000"
    assert row.external_id == "123"
    assert row.source_url == "https://www.encheres-occitanes.fr/ventes/seance/"
    assert row.image_url == "" and row.summary == "" and row.lots_count is None


@pytest.mark.parametrize("message", [
    "Pas de vente à venir pour l'instant.", "Pas de vente à venir pour l’instant.",
])
def test_occitanes_accepts_explicit_empty_calendar(monkeypatch, message):
    source = SOURCES["occitanes-public-calendar"]
    CalendarHttp.responses = {source["url"]: f"<main><h1>Ventes à venir</h1><p>{message}</p></main>"}
    monkeypatch.setattr(connectors, "RespectfulHttpClient", CalendarHttp)
    assert connectors.run_connector(source) == []


@pytest.mark.parametrize("html", [
    "<main>Maintenance</main>",
    '<div class="elementor type-ventes post-123"><h2>Vente sans date</h2></div>',
    '<div class="elementor type-ventes post-123"><h2>Vente sans date</h2></div><p>Pas de vente à venir pour l’instant.</p>',
])
def test_occitanes_broken_page_still_fails(monkeypatch, html):
    source = SOURCES["occitanes-public-calendar"]
    CalendarHttp.responses = {source["url"]: html}
    monkeypatch.setattr(connectors, "RespectfulHttpClient", CalendarHttp)
    with pytest.raises(ValueError, match="structure à vérifier"):
        connectors.run_connector(source)

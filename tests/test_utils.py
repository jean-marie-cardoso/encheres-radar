from datetime import UTC, datetime

from app.utils import (
    absolute_url, ensure_utc, infer_french_coordinates, infer_french_region,
    make_dedup_key, parse_datetime, slugify, to_paris,
)


def test_slugify_french_text():
    assert slugify("Véhicules & matériels d’atelier") == "vehicules-materiels-d-atelier"


def test_dedup_is_stable():
    date = datetime(2026, 8, 20, 10, tzinfo=UTC)
    first = make_dedup_key("Vente de véhicules", date, "Lyon", "Maison A")
    second = make_dedup_key("Vente de véhicules", date, "Lyon", "Maison A")
    assert first == second


def test_absolute_url_rejects_unsafe_scheme():
    assert absolute_url("https://example.fr/ventes/", "javascript:alert(1)") == ""
    assert absolute_url("https://example.fr/ventes/", "/vente/42") == "https://example.fr/vente/42"


def test_sqlite_naive_datetimes_are_read_as_utc():
    value = ensure_utc(datetime(2026, 11, 10, 0, 0))
    assert value.tzinfo == UTC
    assert value.hour == 0


def test_iso_date_keeps_month_and_day_order():
    value = to_paris(parse_datetime("2026-09-03T10:00"))
    assert value is not None
    assert (value.month, value.day, value.hour) == (9, 3, 10)


def test_infer_french_region_from_postal_code_and_city():
    assert infer_french_region("25000", "") == "Bourgogne-Franche-Comté"
    assert infer_french_region("O6", "Nice") == "Provence-Alpes-Côte d’Azur"
    assert infer_french_region("", "Angers / Saumur") == "Pays de la Loire"
    assert infer_french_region("", "Noyal-Châtillon-sur-Seiche") == "Bretagne"
    assert infer_french_region("", "Ville inconnue") == ""


def test_infer_french_coordinates_from_simple_and_grouped_city():
    assert infer_french_coordinates("Troyes") == ("48.2973", "4.0744")
    assert infer_french_coordinates("Angers / Saumur") == ("47.4784", "-0.5632")
    assert infer_french_coordinates("Le Pizou") == ("45.0258", "0.0633")
    assert infer_french_coordinates("Ville inconnue") == (None, None)

from datetime import date

import pytest

from app.brocantes import _parse_item, _relevant_event


@pytest.mark.parametrize("title", [
    "Réderie du village",
    "Réderies de printemps",
    "REDERIE D’AUTOMNE",
    "Foire à tout",
    "Foires à tout du canton",
    "Foire-à-tout solidaire",
])
def test_keep_regional_secondhand_sale_names(title):
    assert _relevant_event(title, "")


@pytest.mark.parametrize("description", [
    "La réderie annuelle rassemble les habitants.",
    "Une foire à tout est organisée dans le centre.",
])
def test_regional_sale_name_in_description_is_enough(description):
    assert _relevant_event("Rendez-vous du village", description)


@pytest.mark.parametrize("title", ["Réderie du village", "Foire à tout"])
def test_parser_keeps_regional_secondhand_sale_names(title):
    item = {
        "uuid": "regional-event",
        "uri": "https://data.datatourisme.fr/test/regional-event",
        "label": {"fr": title},
        "type": ["GarageSale"],
        "takesPlaceAt": [{"startDate": "2030-06-12", "endDate": "2030-06-12"}],
    }

    events = _parse_item(item, "GarageSale", reference_date=date(2030, 6, 1))

    assert len(events) == 1
    assert events[0]["title"] == title


@pytest.mark.parametrize("title", [
    "Exposition photographique",
    "Foire aux manèges",
    "Fête de la science",
    "Déballage de cadeaux pour Noël",
    "Grand déballage",
    "Atelier déballage de matériel neuf",
    "Foire agricole",
])
def test_added_names_do_not_admit_unrelated_supplier_categories(title):
    assert not _relevant_event(title, "Animations pour toute la famille")

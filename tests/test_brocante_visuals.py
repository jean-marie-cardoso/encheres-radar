from datetime import UTC, datetime
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from app.main import templates


TYPE_LABELS = {"brocante": "Brocante", "vide-grenier": "Vide-grenier", "braderie": "Braderie"}


def render_card(event_id, event_type, title="Marché de seconde main", **context):
    event = SimpleNamespace(
        id=event_id, event_type=event_type, title=title, slug="evenement-test",
        start_at=datetime(2030, 6, 12, 7, tzinfo=UTC), end_at=None, start_time_known=True,
        has_broad_schedule=False, city="Lyon", region="Auvergne-Rhône-Alpes",
        description="", price_text="", schedule_text="", producer_name="Office de tourisme",
        listings=[], website_url="",
    )
    html = templates.get_template("partials/brocante_card.html").render(
        event=event, brocante_type_labels=TYPE_LABELS, distances={}, **context,
    )
    return BeautifulSoup(html, "html.parser")


@pytest.mark.parametrize("event_type", list(TYPE_LABELS))
@pytest.mark.parametrize("variant", [0, 1, 2])
def test_each_brocante_type_supports_three_deterministic_visuals(event_type, variant):
    card = render_card(30 + variant, event_type)
    visual = card.select_one(".brocante-card-date")
    assert f"brocante-visual-{event_type}" in visual["class"]
    assert f"brocante-variant-{variant}" in visual["class"]
    assert visual.select_one(".brocante-illustration-label").get_text() == "Illustration"
    assert "12 juin 2030" in visual.select_one("strong").get_text()
    assert card.select_one("[style]") is None
    assert card.select_one("script") is None


@pytest.mark.parametrize("event_type,title,visual_type", [
    ("unknown", "Réderie annuelle", "brocante"),
    ("unknown", "Grande BRADERIE", "braderie"),
    ("vide-grenier", "Braderie de printemps", "braderie"),
    ("brocante", "Braderie du centre", "braderie"),
])
def test_visual_fallback_and_braderie_title_priority(event_type, title, visual_type):
    visual = render_card(44, event_type, title).select_one(".brocante-card-date")
    assert f"brocante-visual-{visual_type}" in visual["class"]
    assert "brocante-variant-2" in visual["class"]


def test_same_event_keeps_its_visual_after_filtering_or_reloading():
    first = render_card(49, "vide-grenier", filters={})
    filtered = render_card(49, "vide-grenier", filters={"region": "Auvergne-Rhône-Alpes", "date": "weekend"})
    reloaded = render_card(49, "vide-grenier", filters={})
    assert first.select_one(".brocante-card-date")["class"] == filtered.select_one(".brocante-card-date")["class"]
    assert first.select_one(".brocante-card-date")["class"] == reloaded.select_one(".brocante-card-date")["class"]


def test_all_nine_visual_assets_are_valid_lightweight_webp_and_mapped_in_css():
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    css = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    expected = {
        f".brocante-visual-{event_type}" + (f".brocante-variant-{variant}" if variant else ""):
        f"/static/images/brocantes/{event_type}" + (f"-v{variant + 1}" if variant else "") + ".webp"
        for event_type in TYPE_LABELS for variant in range(3)
    }
    mapped = {}
    for selector, declaration in re.findall(r"(?m)^(\.brocante-visual-[^{\n]+)\s*\{([^}]+)\}", css):
        match = re.search(r"url\(['\"](/static/images/brocantes/[^?'\"\)]+)(?:\?[^'\"\)]*)?['\"]\)", declaration)
        if match:
            mapped[selector.strip()] = match[1]

    assert mapped == expected
    assert len(set(mapped.values())) == 9
    for public_path in mapped.values():
        path = static_dir / public_path.removeprefix("/static/")
        assert path.is_file(), public_path
        assert path.suffix == ".webp"
        data = path.read_bytes()
        assert 12 < len(data) < 200_000, public_path
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP", public_path
        assert int.from_bytes(data[4:8], "little") + 8 == len(data), public_path

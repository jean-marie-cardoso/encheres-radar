from types import SimpleNamespace

import httpx
import pytest

from app import brocantes


def page(items, total, next_url=None):
    return {"objects": items, "meta": {"total": total, "next": next_url}}


def mock_catalog(monkeypatch, responses):
    real_client = httpx.Client
    requests = []

    def handler(request):
        key = (request.url.params.get("type"), request.url.params.get("page", "1"))
        requests.append(key)
        return httpx.Response(200, json=responses.get(key, page([], 0)))

    monkeypatch.setattr(brocantes, "get_settings", lambda: SimpleNamespace(
        scraper_user_agent="Tests sans reseau", scraper_timeout_seconds=5,
        max_pages_per_source=20, brocante_ingest_interval_minutes=360,
        ingest_interval_minutes=60,
    ))
    monkeypatch.setattr(brocantes.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    monkeypatch.setattr(brocantes, "_parse_item", lambda item, requested_type, **kwargs: [
        {"uuid": item.get("uuid"), "type": requested_type},
    ])
    return requests


def test_duplicate_uuid_in_same_page_is_rejected_even_when_total_matches(monkeypatch):
    mock_catalog(monkeypatch, {
        ("BricABrac", "1"): page([{"uuid": "same"}, {"uuid": "same"}], 2),
    })
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


def test_duplicate_uuid_across_pages_is_rejected_even_when_total_matches(monkeypatch):
    requests = mock_catalog(monkeypatch, {
        ("BricABrac", "1"): page(
            [{"uuid": "first"}, {"uuid": "second"}], 4,
            "/v1/catalog?type=BricABrac&page=2",
        ),
        ("BricABrac", "2"): page([{"uuid": "second"}, {"uuid": "third"}], 4),
    })
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")
    assert requests == [("BricABrac", "1"), ("BricABrac", "2")]


@pytest.mark.parametrize("item", [
    {}, {"uuid": None}, {"uuid": ""}, {"uuid": "   "},
    {"uuid": 123}, {"uuid": []},
])
def test_missing_or_invalid_uuid_is_rejected(monkeypatch, item):
    mock_catalog(monkeypatch, {("BricABrac", "1"): page([item], 1)})
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


def test_same_uuid_in_different_categories_is_allowed(monkeypatch):
    requests = mock_catalog(monkeypatch, {
        ("BricABrac", "1"): page([{"uuid": "shared-event"}], 1),
        ("GarageSale", "1"): page([{"uuid": "shared-event"}], 1),
    })
    result = brocantes.fetch_datatourisme_events("test-key")
    assert result == [
        {"uuid": "shared-event", "type": "BricABrac"},
        {"uuid": "shared-event", "type": "GarageSale"},
    ]
    assert requests == [("BricABrac", "1"), ("GarageSale", "1")]


def test_distinct_uuids_across_pages_and_categories_are_allowed(monkeypatch):
    mock_catalog(monkeypatch, {
        ("BricABrac", "1"): page(
            [{"uuid": "first"}], 2, "/v1/catalog?type=BricABrac&page=2",
        ),
        ("BricABrac", "2"): page([{"uuid": "second"}], 2),
        ("GarageSale", "1"): page([{"uuid": "third"}], 1),
    })
    result = brocantes.fetch_datatourisme_events("test-key")
    assert [item["uuid"] for item in result] == ["first", "second", "third"]

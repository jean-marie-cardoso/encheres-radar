from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app import brocantes


@pytest.fixture
def catalog(monkeypatch):
    """Use real HTTPX response validation without network or database access."""
    state = SimpleNamespace(
        replies=[], requests=[], parsed=[], clock_calls=0,
        now=datetime(2026, 10, 7, 16, 0, tzinfo=UTC),
        settings=SimpleNamespace(
            scraper_user_agent="EncheresRadarTest",
            scraper_timeout_seconds=5,
            max_pages_per_source=20,
            brocante_ingest_interval_minutes=360,
            ingest_interval_minutes=60,
        ),
    )
    real_client = httpx.Client

    def respond(request):
        state.requests.append(request)
        assert state.replies, "Unexpected extra HTTP request"
        reply = state.replies.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        if reply is None:
            return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})
        return httpx.Response(200, json=reply)

    def make_client(**kwargs):
        return real_client(transport=httpx.MockTransport(respond), **kwargs)

    def parse_item(item, requested_type, **kwargs):
        state.parsed.append((item, requested_type, kwargs))
        return [] if item.get("skip") else [{"uuid": item["uuid"], "type": requested_type}]

    def clock():
        result = state.now + timedelta(seconds=state.clock_calls)
        state.clock_calls += 1
        return result

    monkeypatch.setattr(brocantes.httpx, "Client", make_client)
    monkeypatch.setattr(brocantes, "get_settings", lambda: state.settings)
    monkeypatch.setattr(brocantes, "TYPE_LABELS", {"BricABrac": "brocante"})
    monkeypatch.setattr(brocantes, "_parse_item", parse_item)
    monkeypatch.setattr(brocantes, "utcnow", clock)
    return state


def _page(*uuids, total, next_url=None, array_key="objects"):
    meta = {"total": total}
    if next_url is not None:
        meta["next"] = next_url
    return {array_key: [{"uuid": uuid} for uuid in uuids], "meta": meta}


def test_count_mismatch_after_all_pages_refuses_the_snapshot(catalog):
    catalog.replies = [
        _page("one", total=3, next_url="?page=2"),
        _page("two", total=3),
    ]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")
    assert len(catalog.requests) == 2


def test_missing_next_page_is_not_silently_accepted(catalog):
    catalog.replies = [_page("one", "two", total=3)]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


def test_more_objects_than_declared_is_not_accepted(catalog):
    catalog.replies = [_page("one", "two", total=1)]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        {"objects": []},
        {"objects": [], "meta": None},
        {"objects": [], "meta": []},
        {"objects": [], "meta": {}},
        {"meta": {"total": 0}},
        {"objects": {}, "meta": {"total": 0}},
        {"objects": None, "meta": {"total": 0}},
        {"objects": "not-a-list", "meta": {"total": 0}},
        {"objects": [{"uuid": "one"}, None], "meta": {"total": 2}},
        {"objects": [{"uuid": "one"}, "invalid"], "meta": {"total": 2}},
    ],
)
def test_malformed_payload_refuses_the_snapshot(catalog, payload):
    catalog.replies = [payload]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


@pytest.mark.parametrize("total", [-1, "0", 0.5, True, False, None])
def test_total_must_be_a_nonnegative_integer_not_a_boolean(catalog, total):
    catalog.replies = [{"objects": [], "meta": {"total": total}}]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


@pytest.mark.parametrize("array_key", ["objects", "data", "items", "results", "content"])
def test_supported_object_array_names_are_valid(catalog, array_key):
    catalog.replies = [_page("one", total=1, array_key=array_key)]
    assert brocantes.fetch_datatourisme_events("test-key") == [
        {"uuid": "one", "type": "BricABrac"},
    ]


def test_complete_multi_page_catalog_uses_one_frozen_clock(catalog):
    catalog.replies = [
        _page("one", "two", total=3, next_url="?page=2"),
        _page("three", total=3),
    ]
    result = brocantes.fetch_datatourisme_events("test-key")
    assert [item["uuid"] for item in result] == ["one", "two", "three"]
    assert len(catalog.requests) == 2
    assert catalog.requests[0].url.params["type"] == "BricABrac"
    assert catalog.requests[1].url.params["page"] == "2"
    assert catalog.clock_calls == 1
    assert [kwargs.get("now") for _, _, kwargs in catalog.parsed] == [catalog.now] * 3
    assert [kwargs.get("lookahead_until") for _, _, kwargs in catalog.parsed] == [
        catalog.now + timedelta(minutes=360 + 60 + 15),
    ] * 3


def test_changed_total_between_pages_is_rejected_even_when_final_count_matches(catalog):
    catalog.replies = [
        _page("one", total=3, next_url="?page=2"),
        _page("two", total=2),
    ]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")


def test_explicitly_empty_catalog_is_valid(catalog):
    catalog.replies = [_page(total=0)]
    assert brocantes.fetch_datatourisme_events("test-key") == []
    assert catalog.parsed == []


def test_completeness_uses_raw_count_before_relevance_filtering(catalog):
    catalog.replies = [{
        "objects": [{"uuid": "one"}, {"uuid": "irrelevant", "skip": True}],
        "meta": {"total": 2},
    }]
    assert brocantes.fetch_datatourisme_events("test-key") == [
        {"uuid": "one", "type": "BricABrac"},
    ]


def test_page_limit_still_refuses_incomplete_catalog(catalog):
    catalog.settings.max_pages_per_source = 1
    catalog.replies = [_page("one", total=2, next_url="?page=2")]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")
    assert len(catalog.requests) == 1


def test_http_error_is_not_treated_as_an_empty_catalog(catalog):
    catalog.replies = [httpx.Response(503, text="Temporarily unavailable")]
    with pytest.raises(httpx.HTTPStatusError):
        brocantes.fetch_datatourisme_events("test-key")
    assert catalog.parsed == []


def test_totals_are_checked_separately_for_each_event_type(catalog, monkeypatch):
    monkeypatch.setattr(brocantes, "TYPE_LABELS", {
        "BricABrac": "brocante", "GarageSale": "vide-grenier",
    })
    catalog.replies = [_page("one", total=1), _page("two", "three", total=2)]
    result = brocantes.fetch_datatourisme_events("test-key")
    assert result == [
        {"uuid": "one", "type": "BricABrac"},
        {"uuid": "two", "type": "GarageSale"},
        {"uuid": "three", "type": "GarageSale"},
    ]
    assert [request.url.params["type"] for request in catalog.requests] == ["BricABrac", "GarageSale"]
    assert catalog.clock_calls == 1
    assert [kwargs.get("lookahead_until") for _, _, kwargs in catalog.parsed] == [
        catalog.now + timedelta(minutes=360 + 60 + 15),
    ] * 3


def test_second_type_failure_refuses_the_whole_snapshot(catalog, monkeypatch):
    monkeypatch.setattr(brocantes, "TYPE_LABELS", {
        "BricABrac": "brocante", "GarageSale": "vide-grenier",
    })
    catalog.replies = [_page("one", total=1), _page("two", total=2)]
    with pytest.raises(RuntimeError):
        brocantes.fetch_datatourisme_events("test-key")
    assert len(catalog.requests) == 2

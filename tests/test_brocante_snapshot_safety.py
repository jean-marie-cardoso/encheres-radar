from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event as sqlalchemy_event, func, select
from sqlalchemy.orm import Session

from app.brocantes import SOURCE_KEY, _store_snapshot, _validate_snapshot
from app.database import Base
from app.models import BrocanteEvent, BrocanteListing


NOW = datetime(2030, 6, 1, 12, tzinfo=UTC)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def payload(root, *, day=2, finished=False):
    start = NOW + timedelta(days=day)
    if finished:
        start = NOW - timedelta(days=2)
    return {
        "external_id": f"{root}|{start.isoformat()}",
        "source_url": f"https://data.datatourisme.fr/test/{root}",
        "title": f"Brocante {root}", "event_type": "brocante",
        "start_at": start, "end_at": start + timedelta(hours=6),
        "start_time_known": True, "city": "Lyon", "postal_code": "69000",
        "address": "Place du centre", "producer_name": "Office de tourisme test",
    }


def seed(db, values, *, source=SOURCE_KEY, active=True):
    for value in values:
        stored = BrocanteEvent(
            **{key: item for key, item in value.items() if key not in {"external_id", "source_url"}},
            dedup_key=f"seed-{source}-{value['external_id']}", slug="brocante-test",
            first_seen_at=NOW, last_seen_at=NOW, created_at=NOW, updated_at=NOW,
        )
        db.add(stored)
        db.flush()
        db.add(BrocanteListing(
            event_id=stored.id, source_key=source, source_name="Source test",
            external_id=value["external_id"], source_url=value["source_url"],
            is_active=active, first_seen_at=NOW, last_seen_at=NOW,
        ))
    db.commit()


@pytest.mark.parametrize("expected_count,received_count,rejected", [
    (0, 0, False),
    (1, 0, True),
    (19, 0, True),
    (19, 1, False),
    (20, 10, True),
    (20, 11, False),
    (21, 10, True),
    (21, 11, False),
    (20, 20, False),
])
def test_snapshot_root_loss_threshold(db, expected_count, received_count, rejected):
    values = [payload(f"sale-{index}") for index in range(expected_count)]
    seed(db, values)
    if rejected:
        with pytest.raises(RuntimeError):
            _validate_snapshot(db, values[:received_count], NOW)
    else:
        _validate_snapshot(db, values[:received_count], NOW)


@pytest.mark.parametrize("received_count", [0, 10])
def test_rejected_snapshot_never_writes_or_deletes_existing_data(db, received_count):
    values = [payload(f"sale-{index}") for index in range(20)]
    seed(db, values)
    before = list(db.execute(select(BrocanteEvent.id, BrocanteEvent.title).order_by(BrocanteEvent.id)))
    writes = []

    def record_writes(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().split(None, 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    sqlalchemy_event.listen(db.bind, "before_cursor_execute", record_writes)
    try:
        with pytest.raises(RuntimeError):
            _store_snapshot(db, values[:received_count], NOW)
        assert writes == []
        assert list(db.execute(select(BrocanteEvent.id, BrocanteEvent.title).order_by(BrocanteEvent.id))) == before
        assert db.scalar(select(func.count()).select_from(BrocanteListing)) == 20
    finally:
        sqlalchemy_event.remove(db.bind, "before_cursor_execute", record_writes)


def test_expired_events_do_not_make_normal_seasonal_drop_suspicious(db):
    seed(db, [payload(f"expired-{index}", finished=True) for index in range(30)])
    current = payload("current")
    seed(db, [current])
    _validate_snapshot(db, [current], NOW)


def test_empty_snapshot_is_allowed_when_every_existing_event_is_expired(db):
    seed(db, [payload("expired", finished=True)])
    _validate_snapshot(db, [], NOW)


def test_expired_received_payload_does_not_bypass_empty_guard(db):
    seed(db, [payload("current")])
    with pytest.raises(RuntimeError):
        _validate_snapshot(db, [payload("current", finished=True)], NOW)


def test_inactive_listings_and_other_sources_are_ignored(db):
    seed(db, [payload(f"other-{index}") for index in range(25)], source="other-source")
    seed(db, [payload(f"inactive-{index}") for index in range(25)], active=False)
    _validate_snapshot(db, [], NOW)


def test_occurrence_date_changes_keep_same_root_and_are_allowed(db):
    seed(db, [payload(f"weekly-{index}") for index in range(25)])
    _validate_snapshot(db, [payload(f"weekly-{index}", day=9) for index in range(25)], NOW)


def test_multiple_occurrences_do_not_inflate_expected_root_count(db):
    values = [payload(root, day=day) for root in ("first", "second") for day in range(2, 14)]
    seed(db, values)
    _validate_snapshot(db, [payload("first", day=20)], NOW)


def test_many_new_items_do_not_mask_loss_of_existing_roots(db):
    seed(db, [payload(f"old-{index}") for index in range(20)])
    incoming = [payload(f"old-{index}") for index in range(9)]
    incoming.extend(payload(f"new-{index}") for index in range(50))
    with pytest.raises(RuntimeError):
        _validate_snapshot(db, incoming, NOW)

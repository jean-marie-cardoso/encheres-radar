from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.brocantes import _parse_item, _store_snapshot, purge_finished_brocantes
from app.database import Base
from app.models import BrocanteEvent, BrocanteListing
from app.utils import PARIS, ensure_utc


def _item(*, weekdays=None, description="", **period_overrides):
    period = {
        "startDate": "2026-01-01",
        "endDate": "2026-12-31",
        "startTime": "07:00",
        "endTime": "17:00",
    }
    if weekdays is not None:
        period["appliesOnDay"] = weekdays
    period.update(period_overrides)
    return {
        "uuid": "recurrence-regression",
        "uri": "https://data.datatourisme.fr/13/recurrence-regression",
        "label": {"fr": "Brocante de la place"},
        "type": ["BricABrac"],
        "takesPlaceAt": [period],
        "hasDescription": [{"shortDescription": {"fr": description}}],
        "isLocatedAt": {
            "address": {"hasAddressCity": {"label": {"fr": "Lyon"}}},
        },
    }


def _local(value):
    return datetime.fromisoformat(value).replace(tzinfo=PARIS)


def _only_event(item, **kwargs):
    events = _parse_item(item, "BricABrac", **kwargs)
    assert len(events) == 1
    return events[0]


@pytest.mark.parametrize("clock", ["06:00:00", "12:00:00", "17:00:00"])
def test_weekly_occurrence_is_kept_before_or_at_its_end(clock):
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}]),
        now=_local(f"2026-10-07T{clock}"),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-10-07T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-07T17:00")


def test_weekly_occurrence_advances_after_its_end():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}]),
        now=_local("2026-10-07T17:00:01"),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-10-14T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-14T17:00")


def test_weekly_occurrence_uses_the_next_allowed_day_not_always_next_week():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}, {"key": "Friday"}]),
        now=_local("2026-10-07T18:00"),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 9)


def test_explicit_weekly_text_also_advances_after_closing():
    event = _only_event(
        _item(description="Brocante tous les mercredis."),
        now=_local("2026-10-07T18:00"),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 14)


def test_monthly_occurrence_advances_to_the_actual_next_last_sunday():
    event = _only_event(
        _item(description="Brocante tous les derniers dimanches du mois."),
        now=_local("2026-09-27T17:00:01"),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-10-25T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-25T17:00")


@pytest.mark.parametrize(
    "item,now",
    [
        (
            _item(weekdays=[{"key": "Wednesday"}], endDate="2026-10-10"),
            "2026-10-07T18:00",
        ),
        (
            _item(
                description="Brocante tous les derniers dimanches du mois.",
                endDate="2026-10-20",
            ),
            "2026-09-27T18:00",
        ),
        (
            _item(
                weekdays=[{"key": "Wednesday"}],
                startDate="2026-10-07",
                endDate="2026-10-07",
            ),
            "2026-10-07T18:00",
        ),
    ],
)
def test_no_occurrence_is_created_outside_the_source_period(item, now):
    assert _parse_item(item, "BricABrac", now=_local(now)) == []


def test_unknown_end_time_keeps_today_until_the_end_of_the_local_day():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}], endTime=None),
        now=_local("2026-10-07T23:59:58"),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 7)
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-07T23:59:59")


def test_unknown_end_time_advances_after_the_local_day_has_finished():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}], endTime=None),
        now=_local("2026-10-08T00:00"),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 14)


def test_long_validity_without_recurrence_does_not_invent_a_daily_occurrence():
    event = _only_event(_item(), now=_local("2026-10-07T18:00"))
    assert event["start_at"].astimezone(PARIS) == _local("2026-01-01T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-12-31T17:00")


def test_utc_input_is_evaluated_against_the_paris_calendar_day():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}]),
        now=datetime(2026, 10, 6, 23, 30, tzinfo=UTC),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 7)


def test_next_occurrence_preserves_local_hours_across_daylight_saving_change():
    event = _only_event(
        _item(weekdays=[{"key": "Sunday"}]),
        now=datetime(2026, 10, 18, 16, 0, tzinfo=UTC),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-10-25T07:00")
    assert event["start_at"].astimezone(UTC) == datetime(2026, 10, 25, 6, 0, tzinfo=UTC)
    assert event["start_at"].astimezone(PARIS).utcoffset() == timedelta(hours=1)
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-25T17:00")


def test_explicit_reference_date_remains_deterministic_without_now():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}]),
        reference_date=date(2026, 10, 7),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 7)


def test_live_parser_uses_current_instant_for_closed_recurring_events(monkeypatch):
    monkeypatch.setattr("app.brocantes.utcnow", lambda: _local("2026-10-07T18:00").astimezone(UTC))
    event = _only_event(_item(weekdays=[{"key": "Wednesday"}]))
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 14)


def test_lookahead_keeps_today_and_prepares_the_next_real_weekly_occurrence():
    events = _parse_item(
        _item(weekdays=[{"key": "Wednesday"}]), "BricABrac",
        now=_local("2026-10-07T16:00"),
        lookahead_until=_local("2026-10-07T23:15"),
    )
    assert [event["start_at"].astimezone(PARIS).date() for event in events] == [
        date(2026, 10, 7), date(2026, 10, 14),
    ]
    assert len({event["external_id"] for event in events}) == 2


def test_next_weekly_occurrence_survives_purge_without_another_supplier_fetch():
    now = _local("2026-10-07T16:00").astimezone(UTC)
    events = _parse_item(
        _item(weekdays=[{"key": "Wednesday"}]), "BricABrac",
        now=now, lookahead_until=_local("2026-10-07T23:15"),
    )
    # Isolated database: this regression never touches the shared test.db.
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            Base.metadata.create_all(connection, tables=[BrocanteEvent.__table__, BrocanteListing.__table__])
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            assert _store_snapshot(db, events, now) == (2, 0)
            db.commit()
            assert _store_snapshot(db, events, now) == (0, 2)
            db.commit()
            assert len(list(db.scalars(select(BrocanteEvent)))) == 2
            assert len(list(db.scalars(select(BrocanteListing)))) == 2

            assert purge_finished_brocantes(db, _local("2026-10-07T18:00")) == 1
            db.commit()
            remaining = list(db.scalars(select(BrocanteEvent)))
            assert len(remaining) == 1
            assert ensure_utc(remaining[0].start_at).astimezone(PARIS).date() == date(2026, 10, 14)
            listings = list(db.scalars(select(BrocanteListing)))
            assert len(listings) == 1
            assert listings[0].event_id == remaining[0].id
    finally:
        engine.dispose()


@pytest.mark.parametrize("horizon", ["2026-10-07T16:59", "2026-10-07T17:00"])
def test_lookahead_does_not_add_an_occurrence_when_today_covers_the_horizon(horizon):
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}]),
        now=_local("2026-10-07T16:00"), lookahead_until=_local(horizon),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 7)


def test_lookahead_stops_at_the_source_period_end():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}], endDate="2026-10-10"),
        now=_local("2026-10-07T16:00"),
        lookahead_until=_local("2026-10-07T23:15"),
    )
    assert event["start_at"].astimezone(PARIS).date() == date(2026, 10, 7)


def test_lookahead_does_not_repeat_a_fixed_event():
    event = _only_event(
        _item(startDate="2026-10-07", endDate="2026-10-07"),
        now=_local("2026-10-07T16:00"),
        lookahead_until=_local("2026-10-07T23:15"),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-10-07T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-07T17:00")


def test_lookahead_does_not_split_or_repeat_broad_validity_without_recurrence():
    event = _only_event(
        _item(startDate="2026-01-01", endDate="2026-10-07"),
        now=_local("2026-10-07T16:00"),
        lookahead_until=_local("2026-10-07T23:15"),
    )
    assert event["start_at"].astimezone(PARIS) == _local("2026-01-01T07:00")
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-07T17:00")


def test_lookahead_prepares_the_next_monthly_date_without_inventing_a_weekly_date():
    events = _parse_item(
        _item(description="Brocante tous les derniers dimanches du mois."), "BricABrac",
        now=_local("2026-09-27T16:00"),
        lookahead_until=_local("2026-09-27T23:15"),
    )
    assert [event["start_at"].astimezone(PARIS).date() for event in events] == [
        date(2026, 9, 27), date(2026, 10, 25),
    ]


def test_lookahead_keeps_unknown_end_time_until_day_end_before_preparing_next_date():
    event = _only_event(
        _item(weekdays=[{"key": "Wednesday"}], endTime=None),
        now=_local("2026-10-07T16:00"),
        lookahead_until=_local("2026-10-07T23:15"),
    )
    assert event["end_at"].astimezone(PARIS) == _local("2026-10-07T23:59:59")


def test_lookahead_can_cross_midnight_and_covers_the_next_collection_window():
    events = _parse_item(
        _item(weekdays=[{"key": "Wednesday"}, {"key": "Thursday"}], endTime="01:00", startTime="00:00"),
        "BricABrac", now=_local("2026-10-07T00:30"),
        lookahead_until=_local("2026-10-08T02:00"),
    )
    assert [event["start_at"].astimezone(PARIS).date() for event in events] == [
        date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 14),
    ]
    assert len({event["external_id"] for event in events}) == len(events)

"""Separate a real content change from a routine source check."""
from datetime import datetime

from sqlalchemy import inspect

from app.utils import ensure_utc


def content_state(record):
    ignored = {"id", "dedup_key", "first_seen_at", "last_seen_at", "created_at", "updated_at"}
    values = []
    for column in inspect(type(record)).column_attrs:
        if column.key in ignored:
            continue
        value = getattr(record, column.key)
        values.append((column.key, ensure_utc(value) if isinstance(value, datetime) else value))
    return tuple(values)

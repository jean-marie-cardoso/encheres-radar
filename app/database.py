from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
connect_args: dict[str, object] = {}
if settings.database_url.startswith("sqlite"):
    connect_args["check_same_thread"] = False

engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    pool_pre_ping=True,
    future=True,
)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def init_db() -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        # Additive and serialized: web and collector may start together.
        with engine.connect() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            # Avoid scanning all active listings for every catalog event.
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_brocante_listing_event_active ON brocante_listings (event_id, is_active)")
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(auctions)")}
            additions = {
                "start_time_known": "BOOLEAN NOT NULL DEFAULT 0",
                "end_time_known": "BOOLEAN NOT NULL DEFAULT 0",
                "end_is_estimated": "BOOLEAN NOT NULL DEFAULT 1",
                "date_role": "VARCHAR(16) NOT NULL DEFAULT 'date'",
            }
            for name, declaration in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(f"ALTER TABLE auctions ADD COLUMN {name} {declaration}")
            brocante_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(brocante_events)")}
            brocante_additions = {
                "description": "TEXT NOT NULL DEFAULT ''",
                "schedule_text": "TEXT NOT NULL DEFAULT ''",
                "price_text": "VARCHAR(240) NOT NULL DEFAULT ''",
                "website_url": "VARCHAR(1500) NOT NULL DEFAULT ''",
            }
            for name, declaration in brocante_additions.items():
                if name not in brocante_columns:
                    connection.exec_driver_sql(f"ALTER TABLE brocante_events ADD COLUMN {name} {declaration}")
            connection.commit()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

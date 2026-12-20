from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Auction(Base):
    __tablename__ = "auctions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500), index=True)
    slug: Mapped[str] = mapped_column(String(520), index=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    auction_type: Mapped[str] = mapped_column(String(24), default="physical", index=True)
    category: Mapped[str] = mapped_column(String(120), default="Divers", index=True)
    status: Mapped[str] = mapped_column(String(24), default="upcoming", index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    start_time_known: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    end_time_known: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    end_is_estimated: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    date_role: Mapped[str] = mapped_column(String(16), default="date", server_default="date")
    house_name: Mapped[str] = mapped_column(String(240), default="")
    venue_name: Mapped[str] = mapped_column(String(240), default="")
    address: Mapped[str] = mapped_column(String(500), default="")
    postal_code: Mapped[str] = mapped_column(String(24), default="", index=True)
    city: Mapped[str] = mapped_column(String(160), default="", index=True)
    region: Mapped[str] = mapped_column(String(160), default="", index=True)
    country: Mapped[str] = mapped_column(String(120), default="France")
    latitude: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    longitude: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    image_url: Mapped[str] = mapped_column(String(1000), default="")
    lots_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    listings: Mapped[list["AuctionListing"]] = relationship(
        back_populates="auction", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (
        Index("ix_auction_search", "status", "start_at", "region", "category"),
    )


class AuctionListing(Base):
    __tablename__ = "auction_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    auction_id: Mapped[int] = mapped_column(ForeignKey("auctions.id", ondelete="CASCADE"), index=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    source_name: Mapped[str] = mapped_column(String(240))
    external_id: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(1500))
    catalog_url: Mapped[str] = mapped_column(String(1500), default="")
    raw_hash: Mapped[str] = mapped_column(String(64), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    auction: Mapped[Auction] = relationship(back_populates="listings")

    __table_args__ = (
        UniqueConstraint("source_key", "source_url", name="uq_listing_source_url"),
        Index("ix_listing_source_external", "source_key", "external_id"),
    )


class BrocanteEvent(Base):
    __tablename__ = "brocante_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500), index=True)
    slug: Mapped[str] = mapped_column(String(520), index=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    schedule_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    price_text: Mapped[str] = mapped_column(String(240), default="", server_default="")
    website_url: Mapped[str] = mapped_column(String(1500), default="", server_default="")
    event_type: Mapped[str] = mapped_column(String(32), default="brocante", index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    start_time_known: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    organizer: Mapped[str] = mapped_column(String(240), default="")
    venue_name: Mapped[str] = mapped_column(String(240), default="")
    address: Mapped[str] = mapped_column(String(500), default="")
    postal_code: Mapped[str] = mapped_column(String(24), default="", index=True)
    city: Mapped[str] = mapped_column(String(160), default="", index=True)
    region: Mapped[str] = mapped_column(String(160), default="", index=True)
    country: Mapped[str] = mapped_column(String(120), default="France")
    latitude: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    longitude: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    producer_name: Mapped[str] = mapped_column(String(240), default="")
    source_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    listings: Mapped[list["BrocanteListing"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (Index("ix_brocante_search", "start_at", "region", "event_type"),)

    @property
    def has_broad_schedule(self) -> bool:
        """True when DATAtourisme gives a validity period, not one precise date."""
        return bool(self.end_at and (self.end_at - self.start_at).days > 7)


class BrocanteListing(Base):
    __tablename__ = "brocante_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("brocante_events.id", ondelete="CASCADE"), index=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    source_name: Mapped[str] = mapped_column(String(240))
    external_id: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(1500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    event: Mapped[BrocanteEvent] = relationship(back_populates="listings")

    __table_args__ = (
        UniqueConstraint("source_key", "external_id", name="uq_brocante_listing_source_external"),
        Index("ix_brocante_listing_event_active", "event_id", "is_active"),
    )


class SourceRun(Base):
    __tablename__ = "source_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    source_name: Mapped[str] = mapped_column(String(240))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="running", index=True)
    fetched_count: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")


class ObservatoryMonthlySnapshot(Base):
    __tablename__ = "observatory_monthly_snapshots"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    city_count: Mapped[int] = mapped_column(Integer, default=0)
    region_count: Mapped[int] = mapped_column(Integer, default=0)
    source_count: Mapped[int] = mapped_column(Integer, default=0)
    modes_json: Mapped[str] = mapped_column(Text, default="[]")
    categories_json: Mapped[str] = mapped_column(Text, default="[]")
    regions_json: Mapped[str] = mapped_column(Text, default="[]")


class SourceValidationIssue(Base):
    __tablename__ = "source_validation_issues"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    source_name: Mapped[str] = mapped_column(String(240))
    external_id: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(1500))
    auction_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    url_date: Mapped[date] = mapped_column(Date)
    code: Mapped[str] = mapped_column(String(80), index=True)
    severity: Mapped[str] = mapped_column(String(24), default="block", index=True)
    message: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceAlertDelivery(Base):
    __tablename__ = "source_alert_deliveries"

    fingerprint: Mapped[str] = mapped_column(String(300), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(120), index=True)
    recipient: Mapped[str] = mapped_column(String(500))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AuctionSubmission(Base):
    __tablename__ = "auction_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organizer: Mapped[str] = mapped_column(String(240))
    contact_name: Mapped[str] = mapped_column(String(240))
    contact_email: Mapped[str] = mapped_column(String(320))
    title: Mapped[str] = mapped_column(String(500))
    start_at_text: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(120))
    auction_type: Mapped[str] = mapped_column(String(24))
    source_url: Mapped[str] = mapped_column(String(1500))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class CorrectionRequest(Base):
    __tablename__ = "correction_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_type: Mapped[str] = mapped_column(String(24), index=True)
    auction_url: Mapped[str] = mapped_column(String(1500))
    contact_email: Mapped[str] = mapped_column(String(320))
    details: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PrivacyRequest(Base):
    __tablename__ = "privacy_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_type: Mapped[str] = mapped_column(String(32), index=True)
    contact_email: Mapped[str] = mapped_column(String(320))
    details: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class EmailAlertSubscription(Base):
    __tablename__ = "email_alert_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    category: Mapped[str] = mapped_column(String(120), default="")
    region: Mapped[str] = mapped_column(String(160), default="")
    auction_type: Mapped[str] = mapped_column(String(24), default="")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    confirmation_token_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    unsubscribe_token_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("email", "category", "region", "auction_type", name="uq_email_alert_filter"),
    )

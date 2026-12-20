from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class AuctionPayload:
    source_key: str
    source_name: str
    title: str
    start_at: datetime
    source_url: str
    external_id: str = ""
    dedup_hint: str = ""
    display_title: str = ""
    summary: str = ""
    auction_type: str = "physical"
    category: str = "Divers"
    end_at: datetime | None = None
    house_name: str = ""
    venue_name: str = ""
    address: str = ""
    postal_code: str = ""
    city: str = ""
    region: str = ""
    country: str = "France"
    latitude: str | None = None
    longitude: str | None = None
    image_url: str = ""
    catalog_url: str = ""
    lots_count: int | None = None
    is_demo: bool = False
    start_time_known: bool = True
    end_time_known: bool = True
    end_is_estimated: bool = False
    date_role: str = "date"

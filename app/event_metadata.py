"""Event metadata backed by published facts, without filling unknown fields."""

from urllib.parse import urlsplit
from app.utils import normalize_text
from app.auction_times import display_date, date_label
from app.brocante_presentation import brocante_dates


def brocante_search_metadata(event):
    """Different dates stay distinguishable without changing their URLs."""
    title = event.title.strip()
    if event.city and normalize_text(event.city) not in normalize_text(title):
        title += f" à {event.city}"
    date = brocante_dates(event)["label"]
    return {
        "title": f"{title} — {date}",
        "description": f"{title}. {date}. " + (event.description or "Lieu, horaires disponibles et lien vers la source officielle."),
    }


def auction_search_metadata(auction):
    date = f"{date_label(auction)} : {display_date(auction.start_at, auction.start_time_known)}"
    return {"title": f"{auction.title} — {date}", "date": date}


def organizer_metadata(name, listings, sources):
    if not name or not name.strip():
        return None
    result = {"@type": "Organization", "name": name}
    active_keys = {listing.source_key for listing in listings if listing.is_active}
    for source in sources:
        # A group calendar may list other houses. Only a declared matching
        # organizer establishes ownership of the configured official website.
        declared = source.get("defaults", {}).get("house_name", "")
        if source.get("key") not in active_keys or declared.strip().casefold() != name.strip().casefold():
            continue
        parsed = urlsplit(source.get("url", ""))
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            result["url"] = f"{parsed.scheme}://{parsed.netloc}/"
            break
    return result


def brocante_description(event):
    return event.description or (
        f"{event.title}" + (f" à {event.city}. " if event.city else ". ")
        + "Retrouvez le lieu, les horaires disponibles et la source de cet événement."
    )

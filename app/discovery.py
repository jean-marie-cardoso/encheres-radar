"""Small shared helpers for discovery and portable calendar downloads."""
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from app.utils import PARIS, ensure_utc, to_paris, utcnow


def quick_date_bounds(value, now=None):
    today = to_paris(now or utcnow()).date()
    if value == "today":
        first, last = today, today + timedelta(days=1)
    elif value == "weekend":
        first = today + timedelta(days=5 - today.weekday())
        last = first + timedelta(days=2)
    else:
        return None
    return tuple(ensure_utc(datetime.combine(day, time.min, tzinfo=PARIS)) for day in (first, last))


def quick_search_links(path, query):
    values = {key: value for key, value in query.items() if key not in {"page", "day", "horizon", "date"}}
    return [{"label": label, "url": path + "?" + urlencode({**values, "date": value}),
             "active": query.get("date") == value}
            for value, label in (("today", "Aujourd’hui"), ("weekend", "Ce week-end"))]


def itinerary_url(address, city, postal=""):
    if not city:
        return ""
    destination = ", ".join(part for part in (address, postal, city, "France") if part)
    return "https://www.google.com/maps/dir/?" + urlencode({"api": "1", "destination": destination})


def brocante_calendar_content(event, url):
    def escape(value):
        return value.replace("\r", "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    start = ensure_utc(event.start_at)
    if event.start_time_known:
        # The model does not distinguish a real end time from the end-of-day fallback.
        dates = [f"DTSTART:{start:%Y%m%dT%H%M%SZ}"]
    else:
        end_day = to_paris(event.end_at or start).date() + timedelta(days=1)
        dates = [f"DTSTART;VALUE=DATE:{to_paris(start):%Y%m%d}", f"DTEND;VALUE=DATE:{end_day:%Y%m%d}"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Encheres Radar//FR", "CALSCALE:GREGORIAN",
             "BEGIN:VEVENT", f"UID:brocante-{event.id}@encheresradar.fr", f"DTSTAMP:{utcnow():%Y%m%dT%H%M%SZ}",
             *dates, "SUMMARY:" + escape(event.title),
             "LOCATION:" + escape(", ".join(filter(None, (event.address, event.postal_code, event.city)))),
             "DESCRIPTION:" + escape("Vérifiez les horaires sur la source officielle. " + (event.schedule_text or "")),
             "URL:" + url, "END:VEVENT", "END:VCALENDAR"]
    # RFC 5545: folded UTF-8 lines, at most 75 octets (not characters).
    folded = []
    for line in lines:
        chunk = ""
        for character in line:
            if len((chunk + character).encode("utf-8")) > 75:
                folded.append(chunk)
                chunk = " "
            chunk += character
        folded.append(chunk)
    return "\r\n".join(folded) + "\r\n"

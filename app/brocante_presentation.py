"""Dates publiques : une période courte n'est pas une simple date de début."""
from app.auction_times import display_date
from app.utils import ensure_utc, format_fr_datetime, to_paris, utcnow


def brocante_dates(event, now=None):
    now = ensure_utc(now or utcnow())
    if event.has_broad_schedule:
        return {"label": "Jours précis à confirmer", "status": "Calendrier incomplet", "period": False}
    start = to_paris(event.start_at)
    end = to_paris(event.end_at) if event.end_at else start
    period = end.date() > start.date()
    if period:
        end_label = format_fr_datetime(end).split(" à ", 1)[0]
        if (start.year, start.month) == (end.year, end.month):
            start_label = str(start.day)
        else:
            start_label = format_fr_datetime(start, with_year=start.year != end.year).split(" à ", 1)[0]
        label = f"Du {start_label} au {end_label}"
    else:
        label = display_date(event.start_at, event.start_time_known)
    status = "À venir"
    if ensure_utc(event.start_at) <= now <= ensure_utc(event.end_at or event.start_at):
        status = "En cours" if period or event.start_time_known else "Aujourd’hui"
    elif start.date() == to_paris(now).date():
        status = "Aujourd’hui"
    return {"label": label, "status": status, "period": period}

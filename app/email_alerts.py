from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta
from email.message import EmailMessage
from urllib.parse import urlencode

from sqlalchemy import select

from app.alerting import send_email_message
from app.config import get_settings
from app.database import SessionLocal
from app.models import Auction, EmailAlertSubscription
from app.utils import ensure_utc, format_fr_datetime, utcnow

logger = logging.getLogger(__name__)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def email_alerts_configured() -> bool:
    settings = get_settings()
    return bool(
        settings.public_email_alerts_enabled
        and settings.public_email_alerts_from
        and settings.smtp_host
    )


def send_confirmation_email(email: str, token: str, filters: str) -> None:
    settings = get_settings()
    message = EmailMessage()
    message["Subject"] = "Confirmez votre alerte Enchères Radar"
    message["From"] = settings.public_email_alerts_from
    message["To"] = email
    url = f"{settings.base_url}/alertes-email/confirmer?{urlencode({'token': token})}"
    message.set_content(
        "Vous avez demandé une alerte hebdomadaire Enchères Radar.\n\n"
        f"Recherche : {filters}\n\n"
        f"Confirmer : {url}\n\n"
        "Si vous n’êtes pas à l’origine de cette demande, ignorez ce message."
    )
    send_email_message(settings, message, [email])


def _auction_query(subscription: EmailAlertSubscription):
    now = utcnow()
    query = select(Auction).where(
        Auction.status.in_(["upcoming", "live"]),
        Auction.start_at >= now,
        Auction.start_at < now + timedelta(days=8),
    )
    if subscription.category:
        query = query.where(Auction.category == subscription.category)
    if subscription.region:
        query = query.where(Auction.region == subscription.region)
    if subscription.auction_type:
        query = query.where(Auction.auction_type == subscription.auction_type)
    return query.order_by(Auction.start_at.asc()).limit(30)


def send_weekly_email_alerts() -> dict:
    if not email_alerts_configured():
        return {"status": "disabled", "sent": 0}
    settings = get_settings()
    now = utcnow()
    sent = 0
    with SessionLocal() as db:
        subscriptions = db.scalars(select(EmailAlertSubscription).where(
            EmailAlertSubscription.status == "active",
        )).all()
        for subscription in subscriptions:
            if subscription.last_sent_at and ensure_utc(subscription.last_sent_at) > now - timedelta(days=6):
                continue
            auctions = db.scalars(_auction_query(subscription)).all()
            unsubscribe_token = new_token()
            subscription.unsubscribe_token_hash = token_hash(unsubscribe_token)
            message = EmailMessage()
            message["Subject"] = f"Enchères Radar : {len(auctions)} vente(s) pour votre recherche"
            message["From"] = settings.public_email_alerts_from
            message["To"] = subscription.email
            lines = ["Votre sélection des 7 prochains jours", ""]
            if auctions:
                for auction in auctions:
                    lines.extend([
                        f"{format_fr_datetime(auction.start_at)} — {auction.title}",
                        f"{auction.city or 'Lieu non indiqué'} — {settings.base_url}/encheres/{auction.id}/{auction.slug}",
                        "",
                    ])
            else:
                lines.extend(["Aucune vente ne correspond actuellement à vos filtres.", ""])
            unsubscribe_url = f"{settings.base_url}/alertes-email/desabonner?{urlencode({'token': unsubscribe_token})}"
            lines.extend(["Modifier votre recherche : inscrivez une nouvelle alerte sur le site.", f"Se désabonner : {unsubscribe_url}"])
            message.set_content("\n".join(lines))
            try:
                send_email_message(settings, message, [subscription.email])
            except Exception:
                logger.exception("Impossible d’envoyer l’alerte publique %s", subscription.id)
                continue
            subscription.last_sent_at = now
            sent += 1
        db.commit()
    return {"status": "sent" if sent else "nothing_due", "sent": sent}

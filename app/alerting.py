from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from sqlalchemy import select

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.ingestion.service import load_sources
from app.models import SourceAlertDelivery, SourceRun
from app.utils import ensure_utc, utcnow

logger = logging.getLogger(__name__)


def _failure_incidents(db, threshold: int) -> list[dict]:
    runs = db.scalars(select(SourceRun).order_by(SourceRun.started_at.desc())).all()
    runs_by_source: dict[str, list[SourceRun]] = {}
    for run in runs:
        runs_by_source.setdefault(run.source_key, []).append(run)

    incidents: list[dict] = []
    for source in load_sources():
        if not source.get("enabled", False):
            continue
        consecutive: list[SourceRun] = []
        for run in runs_by_source.get(source["key"], []):
            if run.status != "error":
                break
            consecutive.append(run)
        if len(consecutive) < threshold:
            continue
        incident_start = consecutive[-1]
        latest = consecutive[0]
        incidents.append({
            "fingerprint": f"repeated-error:{source['key']}:{incident_start.id}",
            "source_key": source["key"],
            "source_name": source.get("name", source["key"]),
            "count": len(consecutive),
            "last_error": latest.error_message or "Erreur non détaillée",
            "detected_at": ensure_utc(latest.started_at),
        })
    return incidents


def _recipients(value: str) -> list[str]:
    return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]


def send_email_message(settings: Settings, message: EmailMessage, recipients: list[str]) -> None:
    if settings.smtp_security not in {"none", "starttls", "ssl"}:
        raise ValueError("SMTP_SECURITY doit valoir none, starttls ou ssl")
    context = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        client = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20, context=context)
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with client:
        if settings.smtp_security == "starttls":
            client.starttls(context=context)
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(message, to_addrs=recipients)


def _send_email(settings: Settings, incidents: list[dict]) -> None:
    recipients = _recipients(settings.alert_email_to)
    if not recipients:
        raise ValueError("ALERT_EMAIL_TO est vide")
    message = EmailMessage()
    message["Subject"] = f"[Enchères Radar] {len(incidents)} source(s) en erreur"
    message["From"] = settings.alert_email_from
    message["To"] = ", ".join(recipients)
    lines = [
        "Enchères Radar a détecté des échecs répétés.",
        "",
    ]
    for incident in incidents:
        lines.extend([
            f"Source : {incident['source_name']}",
            f"Échecs consécutifs : {incident['count']}",
            f"Dernière erreur : {incident['last_error']}",
            "",
        ])
    lines.extend([
        f"Administration : {settings.base_url}/administration",
        "Un seul courriel est envoyé par incident. Une nouvelle alerte sera possible après rétablissement.",
    ])
    message.set_content("\n".join(lines))

    send_email_message(settings, message, recipients)


def send_source_alert_notifications() -> dict:
    settings = get_settings()
    if not settings.alert_email_enabled:
        return {"status": "disabled", "sent": 0}
    if not settings.smtp_host or not settings.alert_email_to or not settings.alert_email_from:
        logger.error("Alertes courriel activées mais configuration SMTP incomplète")
        return {"status": "misconfigured", "sent": 0}

    with SessionLocal() as db:
        incidents = _failure_incidents(db, settings.source_alert_failure_threshold)
        pending = [
            incident for incident in incidents
            if db.get(SourceAlertDelivery, incident["fingerprint"]) is None
        ]
        if not pending:
            return {"status": "no_new_alert", "sent": 0}
        try:
            _send_email(settings, pending)
        except Exception as exc:
            logger.exception("Échec d'envoi des alertes courriel")
            return {"status": "error", "sent": 0, "error": str(exc)}
        sent_at = utcnow()
        for incident in pending:
            db.add(SourceAlertDelivery(
                fingerprint=incident["fingerprint"],
                source_key=incident["source_key"],
                recipient=settings.alert_email_to,
                sent_at=sent_at,
            ))
        db.commit()
        logger.warning("Alerte courriel envoyée pour %s source(s)", len(pending))
        return {"status": "sent", "sent": len(pending)}

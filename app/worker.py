from __future__ import annotations

import logging
import signal
import time

from app.alerting import send_source_alert_notifications
from app.brocantes import run_brocante_source_if_due
from app.email_alerts import send_weekly_email_alerts
from app.config import get_settings
from app.database import init_db
from app.ingestion.service import IngestionBusyError, run_all_sources, seed_demo_if_needed

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("auction-worker")
stop_requested = False


def _stop(*_args) -> None:
    global stop_requested
    stop_requested = True


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    settings = get_settings()
    init_db()
    seed_demo_if_needed()
    while not stop_requested:
        logger.info("Démarrage de la collecte automatique")
        try:
            logger.info("Collecte terminée: %s", run_all_sources())
            brocante_result = run_brocante_source_if_due()
            if brocante_result.get("status") not in {"disabled", "not_due"}:
                logger.info("Collecte brocantes terminée: %s", brocante_result)
            alert_result = send_source_alert_notifications()
            if alert_result.get("status") not in {"disabled", "no_new_alert"}:
                logger.info("État des alertes courriel: %s", alert_result)
            public_alert_result = send_weekly_email_alerts()
            if public_alert_result.get("status") not in {"disabled", "nothing_due"}:
                logger.info("État des alertes publiques: %s", public_alert_result)
        except IngestionBusyError:
            logger.info("Collecte ignorée : une synchronisation est déjà en cours")
        deadline = time.monotonic() + settings.ingest_interval_minutes * 60
        while not stop_requested and time.monotonic() < deadline:
            time.sleep(1)
    logger.info("Arrêt du worker")


if __name__ == "__main__":
    main()

"""Worker d'alerting (module G, SCRUM-56).

Toutes les ALERT_CHECK_INTERVAL secondes (60 par défaut), il évalue les règles d'alerte
actives, enregistre les alertes déclenchées dans MongoDB et envoie les notifications.
Lancé par le service « alert-worker » de docker-compose : python worker.py
"""
import logging
import signal
import time

from app import create_app
from app.services.alerts import check_rules

logging.basicConfig(level=logging.INFO, format="%(asctime)s [alert-worker] %(levelname)s %(message)s")
log = logging.getLogger("alert-worker")
running = True


def _stop(*_):
    global running
    running = False


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    app = create_app({"SESSION_TYPE": None, "WORKER": True})  # le worker n'a pas besoin de sessions
    interval = app.config["ALERT_CHECK_INTERVAL"]
    log.info("démarré : vérification des règles toutes les %s s", interval)
    while running:
        started = time.time()
        with app.app_context():
            try:
                report = check_rules()
                fired = [r for r in report if r["status"] == "triggered"]
                silent = [r for r in report if r["status"] == "cooldown"]
                log.info("%d règle(s) vérifiée(s), %d alerte(s) déclenchée(s), %d en silence (cooldown)",
                         len(report), len(fired), len(silent))
                for r in fired:
                    log.warning("ALERTE « %s » (valeur %s)", r["rule"], r.get("value"))
                for r in silent:
                    log.info("« %s » dépasse toujours le seuil (valeur %s) mais reste en silence", r["rule"], r.get("value"))
            except Exception as exc:  # Elasticsearch ou MongoDB indisponible : on réessaie au tour suivant
                log.error("vérification impossible : %s", exc)
        while running and time.time() - started < interval:
            time.sleep(1)
    log.info("arrêté")


if __name__ == "__main__":
    main()

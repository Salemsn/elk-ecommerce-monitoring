"""Alertes en temps réel par WebSocket.

    worker (alert-worker) ──publie──▶ Redis, canal « lm:alerts » ──▶ application web ──WebSocket──▶ navigateurs

Le worker tourne dans un autre conteneur que l'application web : ils communiquent par le
mécanisme « publish / subscribe » de Redis. Chaque connexion WebSocket (/ws/alerts) s'abonne
au canal et transmet immédiatement les messages au navigateur, sans qu'il ait besoin de
redemander toutes les X secondes (fini le « polling »).
"""
import json
import time

from flask import current_app
from flask_login import current_user
from flask_sock import ConnectionClosed, Sock

from ..extensions import cache_client

CHANNEL = "lm:alerts"
PING_EVERY = 25  # secondes : garde la connexion ouverte et détecte les navigateurs partis
sock = Sock()


def publish(event, **data):
    """Diffuse un événement (« alert », « ack ») à tous les navigateurs connectés. Ne lève jamais."""
    try:
        return cache_client().publish(CHANNEL, json.dumps({"event": event, **data}, default=str))
    except Exception as exc:  # Redis indisponible : l'alerte reste enregistrée, seule la diffusion échoue
        current_app.logger.warning("Diffusion temps réel impossible : %s", exc)
        return 0


@sock.route("/ws/alerts")
def alerts_socket(ws):
    """Canal WebSocket des alertes, réservé à l'administrateur."""
    from .alerts import open_count

    if not current_user.is_authenticated or not current_user.is_admin:
        ws.close(reason=1008, message="Réservé à l'administrateur")
        return
    pubsub = cache_client().pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe(CHANNEL)
    try:
        ws.send(json.dumps({"event": "hello", "open": open_count()}))
        last = time.time()
        while ws.connected:
            message = pubsub.get_message(timeout=1.0)
            if message:
                data = message["data"]
                ws.send(data.decode() if isinstance(data, bytes) else data)
            elif time.time() - last > PING_EVERY:
                ws.send('{"event": "ping"}')
                last = time.time()
    except ConnectionClosed:
        pass  # onglet fermé
    finally:
        pubsub.close()

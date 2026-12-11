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


@sock.route("/ws/files/<file_id>")
def file_stream(ws, file_id):
    """Streaming de l'indexation d'un fichier : un message « progress » toutes les ~0,8 s, puis « done »."""
    from .files import get_file_doc, refresh_status, stream_snapshot

    if not current_user.is_authenticated or not current_user.is_admin:
        ws.close(reason=1008, message="Réservé à l'administrateur")
        return
    doc = get_file_doc(file_id)
    if not doc:
        ws.close(reason=1008, message="Fichier introuvable")
        return
    interval = current_app.config.get("STREAM_INTERVAL", 0.8)
    start = prev_t = last_change = time.time()
    prev, peak = 0, 0.0
    try:
        while ws.connected:
            try:
                snap = stream_snapshot(doc)
            except Exception as exc:  # index pas encore créé, Elasticsearch occupé…
                snap = {"indexed": prev, "expected": doc["expected_count"], "levels": {}, "timeline": [], "warning": str(exc)[:120]}
            now = time.time()
            rate = (snap["indexed"] - prev) / max(now - prev_t, 1e-3)
            peak = max(peak, rate)
            if snap["indexed"] != prev:
                last_change = now
            snap.update(event="progress", elapsed=round(now - start, 1), rate=round(rate, 1), peak_rate=round(peak, 1))
            ws.send(json.dumps(snap))
            prev, prev_t = snap["indexed"], now
            finished = snap["indexed"] >= snap["expected"]
            # Lignes identiques à des logs déjà indexés (RM11) : le compte s'arrête avant le total attendu
            stalled = snap["indexed"] > 0 and now - last_change > 20
            if finished or stalled or now - start > 600:
                final = refresh_status(get_file_doc(file_id))
                ws.send(json.dumps({"event": "done", "status": final["status"], "message": final.get("status_message", ""),
                                    "indexed": snap["indexed"], "elapsed": snap["elapsed"],
                                    "avg_rate": round(snap["indexed"] / max(snap["elapsed"], 0.1), 1)}))
                ws.receive(timeout=5)  # laisse le navigateur lire le dernier message et fermer lui-même
                break
            time.sleep(interval)
    except ConnectionClosed:
        pass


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

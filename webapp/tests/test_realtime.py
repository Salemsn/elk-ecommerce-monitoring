"""Alertes en temps réel : Redis pub/sub + WebSocket /ws/alerts."""
import json
import threading
import time

import pytest
import simple_websocket
from werkzeug.serving import make_server

from app.services import realtime


def _next_message(pubsub, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        msg = pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        if msg:
            return json.loads(msg["data"])
    return None


def test_new_alert_and_ack_are_published(admin_client, clients):
    pubsub = clients["redis"].pubsub()
    pubsub.subscribe(realtime.CHANNEL)
    admin_client.post("/api/v1/alerts/rules", json={"name": "Erreurs panier", "threshold": 1, "filters": {"service": "cart"}})
    clients["es"].counts = {"'cart'": 3}
    admin_client.post("/api/v1/alerts/check")
    msg = _next_message(pubsub)
    assert msg["event"] == "alert" and msg["alert"]["rule_name"] == "Erreurs panier" and msg["open"] == 1
    admin_client.post(f"/api/v1/alerts/{msg['alert']['id']}/ack")
    ack = _next_message(pubsub)
    assert ack["event"] == "ack" and ack["open"] == 0


@pytest.fixture
def live_server(app):
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()


def _session_cookie(client):
    return "; ".join(f"{c.key}={c.value}" for c in client._cookies.values())


def test_websocket_pushes_alerts_to_the_browser(app, admin_client, live_server):
    ws = simple_websocket.Client.connect(f"ws://{live_server}/ws/alerts",
                                         headers={"Cookie": _session_cookie(admin_client)})
    try:
        hello = json.loads(ws.receive(timeout=3))
        assert hello == {"event": "hello", "open": 0}
        time.sleep(0.3)   # laisse le serveur s'abonner au canal
        with app.app_context():
            realtime.publish("alert", alert={"id": "x1", "rule_name": "Test", "severity": "critical", "message": "m"}, open=1)
        pushed = json.loads(ws.receive(timeout=3))
        assert pushed["event"] == "alert" and pushed["alert"]["rule_name"] == "Test" and pushed["open"] == 1
    finally:
        ws.close()


def test_websocket_refuses_clients(client_user, live_server):
    ws = simple_websocket.Client.connect(f"ws://{live_server}/ws/alerts",
                                         headers={"Cookie": _session_cookie(client_user)})
    with pytest.raises(simple_websocket.ConnectionClosed):
        ws.receive(timeout=3)

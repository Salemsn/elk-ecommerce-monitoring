"""Sprint 6 : anomalies, alertes, erreurs fréquentes (US07) et abandons de panier (US12)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services import alerts as alerts_svc
from app.services import anomalies


# ------------------------------- Détection d'anomalies -------------------------------
def test_robust_scores_flag_a_spike():
    values = [5, 6, 4, 5, 7, 5, 6, 4, 5, 6] * 3 + [60]
    scores = anomalies.robust_scores(values, window=24)
    assert scores[0] is None and scores[23] is None
    med, scale, last = scores[-1]
    assert med == 5 and last > 20          # le pic sort très nettement du lot
    assert all(s[2] < 3.5 for s in scores[24:-1])  # aucune fausse alerte sur le bruit normal


def _fake_buckets(start, values, minutes=60):
    return [{"key": int((start + timedelta(minutes=minutes * i)).timestamp() * 1000), "doc_count": v,
             "service": {"buckets": [{"key": "payment", "doc_count": v}]},
             "message": {"buckets": [{"key": "Payment gateway timeout after 30s", "doc_count": v}]}}
            for i, v in enumerate(values)]


def test_detect_groups_consecutive_anomalies(app, monkeypatch):
    now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    values = [5] * 30 + [80, 120, 6, 5, 5, 40, 5]
    monkeypatch.setattr(anomalies, "_histogram", lambda start, end, minutes, service=None, scope=None:
                        _fake_buckets(start, values))
    with app.app_context():
        r = anomalies.detect(days=1, interval="1h", sensitivity=3.5, min_count=10, now=now)
    assert len(r["series"]) == len(values) - 24
    assert len(r["incidents"]) == 2
    big = r["incidents"][1]                 # tri du plus récent au plus ancien
    assert big["errors"] == 200 and big["peak"] == 120 and big["service"] == "payment"
    assert big["severity"] == "critical"
    assert r["incidents"][0]["peak"] == 40


def test_anomalies_api_admin_only(admin_client, client_user):
    assert admin_client.get("/api/v1/stats/anomalies?days=7&interval=1h").status_code == 200
    assert client_user.get("/api/v1/stats/anomalies").status_code == 403
    assert admin_client.get("/api/v1/stats/anomalies?interval=2h").status_code == 422


# ------------------------------- Alertes -------------------------------
def test_default_rules_created(admin_client):
    rules = admin_client.get("/api/v1/alerts/rules").json
    assert {r["type"] for r in rules} == {"threshold", "anomaly"} and len(rules) == 3


def test_threshold_rule_triggers_then_cooldown_then_ack(admin_client, clients):
    rule = admin_client.post("/api/v1/alerts/rules", json={
        "name": "Erreurs panier", "severity": "critical", "threshold": 5, "window_minutes": 10,
        "filters": {"service": "cart", "level": ["ERROR"]}, "cooldown_minutes": 30}).json
    assert rule["filters"] == {"service": "cart", "level": ["ERROR"]}
    clients["es"].counts = {"'cart'": 7}    # 7 erreurs « cart » sur la fenêtre

    test = admin_client.post(f"/api/v1/alerts/rules/{rule['id']}/test").json
    assert test["triggered"] and test["value"] == 7 and "seuil 5" in test["message"]
    assert admin_client.get("/api/v1/alerts").json["open"] == 0   # tester n'enregistre rien

    first = admin_client.post("/api/v1/alerts/check").json
    mine = [r for r in first["report"] if r["rule"] == "Erreurs panier"][0]
    assert mine["status"] == "triggered"
    second = admin_client.post("/api/v1/alerts/check").json
    assert [r for r in second["report"] if r["rule"] == "Erreurs panier"][0]["status"] == "cooldown"

    listing = admin_client.get("/api/v1/alerts?status=open").json
    assert listing["open"] == 1
    alert = listing["alerts"][0]
    assert alert["severity"] == "critical" and alert["link"].startswith("/logs?")
    assert "service=cart" in alert["link"] and "date_from=" in alert["link"]
    acked = admin_client.post(f"/api/v1/alerts/{alert['id']}/ack").json
    assert acked["acknowledged"] and acked["acknowledged_by"] == "admin@test.tn"
    assert admin_client.get("/api/v1/alerts?status=open").json["open"] == 0


def test_webhook_notification_is_sent(admin_client, clients, monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.notify.send_webhook", lambda url, text: sent.append((url, text)) or 204)
    admin_client.post("/api/v1/alerts/rules", json={
        "name": "Paiements KO", "threshold": 1, "filters": {"event_type": "payment_failed"},
        "webhook_url": "https://discord.com/api/webhooks/123/abc"})
    clients["es"].counts = {"payment_failed": 3}
    admin_client.post("/api/v1/alerts/check")
    assert sent and sent[0][0] == "https://discord.com/api/webhooks/123/abc"
    assert "Paiements KO" in sent[0][1] and "/logs?" in sent[0][1]
    alert = admin_client.get("/api/v1/alerts").json["alerts"][0]
    assert alert["notifications"] == [{"channel": "webhook", "ok": True, "detail": "HTTP 204"}]


def test_rule_validation_and_permissions(admin_client, client_user):
    assert admin_client.post("/api/v1/alerts/rules", json={"name": "x"}).status_code == 422          # nom trop court
    assert admin_client.post("/api/v1/alerts/rules", json={"name": "Règle", "severity": "grave"}).status_code == 422
    assert admin_client.post("/api/v1/alerts/rules", json={"name": "Règle", "webhook_url": "ftp://x"}).status_code == 422
    assert admin_client.patch("/api/v1/alerts/rules/inconnu", json={"enabled": False}).status_code == 404
    assert client_user.get("/api/v1/alerts").status_code == 403


def test_rule_can_be_disabled_and_deleted(admin_client):
    rule = admin_client.get("/api/v1/alerts/rules").json[0]
    assert admin_client.patch(f"/api/v1/alerts/rules/{rule['id']}", json={"enabled": False}).json["enabled"] is False
    assert admin_client.delete(f"/api/v1/alerts/rules/{rule['id']}").status_code == 204
    assert len(admin_client.get("/api/v1/alerts/rules").json) == 2


# ------------------------------- US07 et US12 -------------------------------
def test_frequent_errors_with_trend(admin_client):
    r = admin_client.get("/api/v1/stats/errors?days=7").json
    top = r["errors"][0]
    assert top["message"] == "Payment gateway timeout after 30s"
    assert top["count"] == 30 and top["share"] == 75.0 and top["trend"] == 50.0   # 30 contre 20 avant
    assert r["errors"][1]["trend"] is None                                       # erreur nouvelle
    assert admin_client.get("/api/v1/stats/errors?days=3").status_code == 422


def test_abandonment_analysis(client_user):
    r = client_user.get("/api/v1/stats/abandonment?days=30").json
    assert r["abandonment_rate"] == 68.0 and r["lost_revenue"] == 51000.0
    assert r["peak_hour"] == 21 and r["by_hour"][21] == 40
    assert r["products"] == [{"product": "Sac à dos urbain", "adds": 20, "abandons": 10, "rate": 50.0, "lost": 899.0}]
    assert r["by_day"][0]["rate"] == 50.0


@pytest.mark.parametrize("url,marker", [("/alertes", "Alertes déclenchées"), ("/anomalies", "Détection d'anomalies"),
                                        ("/erreurs", "Erreurs fréquentes"), ("/abandons", "Analyse des abandons")])
def test_sprint6_pages(admin_client, url, marker):
    r = admin_client.get(url)
    assert r.status_code == 200 and marker in r.get_data(as_text=True)


def test_client_pages_sprint6(client_user):
    assert client_user.get("/abandons").status_code == 200
    for url in ("/alertes", "/anomalies", "/erreurs"):
        assert client_user.get(url).status_code == 403
    assert "Abandons de panier" in client_user.get("/").get_data(as_text=True)


def test_rule_names_are_unique(admin_client, app):
    assert admin_client.post("/api/v1/alerts/rules", json={"name": "Pic d'erreurs de paiement"}).status_code == 409
    with app.app_context():
        alerts_svc.bootstrap_rules()          # second processus : ne crée pas de doublon
    assert len(admin_client.get("/api/v1/alerts/rules").json) == 3

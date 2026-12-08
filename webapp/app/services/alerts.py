"""Module d'alerting (module G : US08, SCRUM-55, SCRUM-56, SCRUM-60).

- Règle « seuil » : nombre de logs correspondant à des filtres sur une fenêtre de temps >= seuil.
- Règle « anomalie » : le dernier intervalle terminé est un pic anormal d'erreurs (services/anomalies.py).
Une alerte déclenchée est enregistrée dans MongoDB (collection « alerts ») puis notifiée.
Le délai de silence (cooldown) évite d'envoyer la même alerte toutes les minutes.
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from bson import ObjectId
from bson.errors import InvalidId
from flask import current_app
from pymongo.errors import DuplicateKeyError

from ..extensions import db, es
from . import anomalies
from .notify import notify
from .realtime import publish
from .text_search import expand_query

SEVERITIES = ["info", "warning", "critical"]
RULE_TYPES = ["threshold", "anomaly"]


class AlertError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _oid(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise AlertError("Identifiant invalide", 404)


# ------------------------------- Règles -------------------------------
DEFAULT_RULES = [
    {"name": "Pic d'erreurs de paiement", "type": "threshold", "severity": "critical",
     "filters": {"service": "payment", "level": ["ERROR", "CRITICAL"]},
     "window_minutes": 5, "threshold": 10, "cooldown_minutes": 15},
    {"name": "Tentatives de connexion échouées", "type": "threshold", "severity": "warning",
     "filters": {"event_type": "login_failed"}, "window_minutes": 10, "threshold": 20, "cooldown_minutes": 30},
    {"name": "Anomalie sur le volume d'erreurs", "type": "anomaly", "severity": "critical", "filters": {},
     "interval": "5m", "sensitivity": 3.5, "min_count": 10, "cooldown_minutes": 30},
]


def bootstrap_rules():
    """Crée les règles par défaut au premier démarrage."""
    # L'application web tourne avec plusieurs processus (gunicorn --workers 2) : l'index unique
    # sur le nom empêche que deux processus créent chacun les mêmes règles en même temps.
    if db().alert_rules.count_documents({}) == 0:
        for rule in DEFAULT_RULES:
            try:
                create_rule(dict(rule))
            except AlertError:
                pass


def _clean_rule(data, partial=False):
    if not partial or "type" in data:
        if data.get("type", "threshold") not in RULE_TYPES:
            raise AlertError("Type de règle inconnu")
    if "severity" in data and data["severity"] not in SEVERITIES:
        raise AlertError("Gravité inconnue")
    filters = data.get("filters")
    if filters is not None:
        data["filters"] = {k: v for k, v in filters.items() if v not in (None, "", [])}
    return data


def create_rule(data):
    data = _clean_rule(data)
    rule = {
        "name": data["name"].strip(),
        "type": data.get("type", "threshold"),
        "severity": data.get("severity", "warning"),
        "enabled": data.get("enabled", True),
        "filters": data.get("filters", {}),
        "window_minutes": data.get("window_minutes", 5),
        "threshold": data.get("threshold", 10),
        "interval": data.get("interval", "5m"),
        "sensitivity": data.get("sensitivity", 3.5),
        "min_count": data.get("min_count", 10),
        "cooldown_minutes": data.get("cooldown_minutes", 15),
        "webhook_url": data.get("webhook_url") or "",
        "email": data.get("email") or "",
        "created_at": _now(),
        "last_checked_at": None,
        "last_triggered_at": None,
        "last_value": None,
    }
    try:
        rule["_id"] = db().alert_rules.insert_one(rule).inserted_id
    except DuplicateKeyError:
        raise AlertError("Une règle porte déjà ce nom", 409)
    return rule


def list_rules():
    return list(db().alert_rules.find().sort("created_at", 1))


def get_rule(rule_id):
    rule = db().alert_rules.find_one({"_id": _oid(rule_id)})
    if not rule:
        raise AlertError("Règle introuvable", 404)
    return rule


def update_rule(rule_id, data):
    rule = get_rule(rule_id)
    data = _clean_rule(dict(data), partial=True)
    if "name" in data:
        data["name"] = data["name"].strip()
    if data:
        try:
            db().alert_rules.update_one({"_id": rule["_id"]}, {"$set": data})
        except DuplicateKeyError:
            raise AlertError("Une règle porte déjà ce nom", 409)
    return get_rule(rule_id)


def delete_rule(rule_id):
    rule = get_rule(rule_id)
    db().alert_rules.delete_one({"_id": rule["_id"]})


# ------------------------------- Évaluation -------------------------------
def _logs_link(filters, start, end):
    params = [("q", filters["q"])] if filters.get("q") else []
    params += [("level", lv) for lv in filters.get("level", [])]
    for key in ("service", "category", "event_type"):
        if filters.get(key):
            params.append((key, filters[key]))
    params += [("date_from", _iso(start)), ("date_to", _iso(end))]
    return "/logs?" + urlencode(params)


def _count(filters, start, end):
    query = [{"range": {"@timestamp": {"gte": start.isoformat(), "lte": end.isoformat()}}}]
    if filters.get("level"):
        query.append({"terms": {"level": filters["level"]}})
    for key in ("service", "category", "event_type"):
        if filters.get(key):
            query.append({"term": {key: filters[key]}})
    must = []
    if filters.get("q"):
        must.append({"simple_query_string": {"query": expand_query(filters["q"])[0], "fields": ["message"],
                                             "default_operator": "and", "lenient": True}})
    return es().count(index=current_app.config["LOGS_INDEX_PATTERN"],
                      query={"bool": {"filter": query, "must": must}})["count"]


def evaluate(rule, now=None):
    """Évalue une règle sans rien enregistrer. Renvoie la valeur mesurée et si l'alerte se déclencherait."""
    now = now or _now()
    filters = rule.get("filters") or {}
    if rule["type"] == "anomaly":
        point = anomalies.latest_is_anomalous(rule.get("interval", "5m"), rule.get("sensitivity", 3.5),
                                              rule.get("min_count", 10), service=filters.get("service"), now=now)
        minutes = anomalies.INTERVALS[rule.get("interval", "5m")]
        if point is None:
            return {"triggered": False, "value": None, "message": "Aucun pic anormal sur le dernier intervalle"}
        start = datetime.fromisoformat(point["t"])
        end = start + timedelta(minutes=minutes)
        return {
            "triggered": True, "value": point["errors"],
            "message": (f"Pic anormal : {point['errors']} erreurs en {minutes} min "
                        f"(attendu ≈ {point['expected']:g}, score {point['score']:g})"),
            "link": _logs_link({"level": anomalies.ERROR_LEVELS, "service": filters.get("service")}, start, end),
        }
    start = now - timedelta(minutes=rule["window_minutes"])
    value = _count(filters, start, now)
    described = ", ".join(f"{k} = {'/'.join(v) if isinstance(v, list) else v}" for k, v in filters.items()) or "tous les logs"
    return {
        "triggered": value >= rule["threshold"], "value": value,
        "message": f"{value} log(s) en {rule['window_minutes']} min (seuil {rule['threshold']}) — {described}",
        "link": _logs_link(filters, start, now),
    }


def check_rules(now=None, send=True):
    """Évalue toutes les règles actives (appelé par le worker chaque minute). Renvoie le compte rendu."""
    now = now or _now()
    report = []
    for rule in db().alert_rules.find({"enabled": True}):
        try:
            result = evaluate(rule, now)
        except Exception as exc:  # Elasticsearch indisponible…
            current_app.logger.error("Règle %s : %s", rule["name"], exc)
            report.append({"rule": rule["name"], "status": "error", "detail": str(exc)[:200]})
            continue
        db().alert_rules.update_one({"_id": rule["_id"]},
                                    {"$set": {"last_checked_at": now, "last_value": result["value"]}})
        if not result["triggered"]:
            report.append({"rule": rule["name"], "status": "ok", "value": result["value"]})
            continue
        last = _aware(rule.get("last_triggered_at"))
        if last and now - last < timedelta(minutes=rule.get("cooldown_minutes", 0)):
            report.append({"rule": rule["name"], "status": "cooldown", "value": result["value"]})
            continue
        alert = {
            "rule_id": rule["_id"], "rule_name": rule["name"], "type": rule["type"], "severity": rule["severity"],
            "message": result["message"], "value": result["value"], "link": result.get("link", "/logs"),
            "triggered_at": now, "acknowledged": False, "acknowledged_at": None, "acknowledged_by": None,
        }
        alert["notifications"] = notify(alert, rule) if send else []
        alert["_id"] = db().alerts.insert_one(alert).inserted_id
        db().alert_rules.update_one({"_id": rule["_id"]}, {"$set": {"last_triggered_at": now}})
        _broadcast_alert(alert)
        report.append({"rule": rule["name"], "status": "triggered", "value": result["value"],
                       "alert_id": str(alert["_id"])})
    return report


# ------------------------------- Alertes déclenchées -------------------------------
def _broadcast_alert(alert):
    """Pousse la nouvelle alerte aux navigateurs ouverts (WebSocket), au même format que l'API."""
    from ..api.schemas import AlertSchema
    publish("alert", alert=AlertSchema().dump(alert), open=open_count())


def list_alerts(status=None, severity=None, limit=100):
    query = {}
    if status == "open":
        query["acknowledged"] = False
    elif status == "acknowledged":
        query["acknowledged"] = True
    if severity:
        query["severity"] = severity
    return list(db().alerts.find(query).sort("triggered_at", -1).limit(limit))


def open_count():
    return db().alerts.count_documents({"acknowledged": False})


def acknowledge(alert_id, user):
    alert = db().alerts.find_one({"_id": _oid(alert_id)})
    if not alert:
        raise AlertError("Alerte introuvable", 404)
    db().alerts.update_one({"_id": alert["_id"]}, {"$set": {
        "acknowledged": True, "acknowledged_at": _now(), "acknowledged_by": user.email}})
    publish("ack", ids=[str(alert["_id"])], open=open_count())
    return db().alerts.find_one({"_id": alert["_id"]})


def acknowledge_all(user):
    n = db().alerts.update_many({"acknowledged": False}, {"$set": {
        "acknowledged": True, "acknowledged_at": _now(), "acknowledged_by": user.email}}).modified_count
    publish("ack", ids="all", open=open_count())
    return n

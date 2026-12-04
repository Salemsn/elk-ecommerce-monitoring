"""Détection d'anomalies sur le volume d'erreurs (module I : SCRUM-58, SCRUM-59, SCRUM-60).

Méthode : pour chaque intervalle (5 min, 15 min ou 1 h), on compare le nombre d'erreurs
à une référence calculée sur les N intervalles précédents :

    score = (valeur - médiane) / max(1,4826 x MAD, 1)

La médiane et le MAD (écart absolu médian) sont des statistiques « robustes » : un pic
passé ne fausse pas la référence, contrairement à la moyenne et à l'écart-type.
Un intervalle est anormal si score >= sensibilité ET valeur >= minimum d'erreurs.
Les intervalles anormaux consécutifs sont regroupés en un seul incident.
"""
from datetime import datetime, timedelta, timezone
from statistics import median

from flask import current_app

from ..extensions import es

INTERVALS = {"5m": 5, "15m": 15, "1h": 60}
ERROR_LEVELS = ["ERROR", "CRITICAL"]


def robust_scores(values, window):
    """Renvoie (médiane, échelle, score) pour chaque point ; None tant que l'historique est insuffisant."""
    out = []
    for i, x in enumerate(values):
        if i < window:
            out.append(None)
            continue
        base = values[i - window:i]
        med = median(base)
        mad = median(abs(v - med) for v in base)
        scale = max(1.4826 * mad, 1.0)  # évite la division par zéro quand les erreurs sont rares
        out.append((med, scale, (x - med) / scale))
    return out


def _histogram(start, end, minutes, service=None, scope=None):
    filters = [{"terms": {"level": ERROR_LEVELS}},
               {"range": {"@timestamp": {"gte": start.isoformat(), "lt": end.isoformat()}}}]
    if service:
        filters.append({"term": {"service": service}})
    filters += scope or []
    res = es().search(
        index=current_app.config["LOGS_INDEX_PATTERN"],
        size=0,
        query={"bool": {"filter": filters}},
        aggs={"per": {
            "date_histogram": {"field": "@timestamp", "fixed_interval": f"{minutes}m", "min_doc_count": 0,
                               "extended_bounds": {"min": start.isoformat(), "max": (end - timedelta(minutes=minutes)).isoformat()}},
            "aggs": {"service": {"terms": {"field": "service", "size": 1}},
                     "message": {"terms": {"field": "message.raw", "size": 1}}},
        }},
    )
    return res["aggregations"]["per"]["buckets"]


def detect(days=30, interval="1h", sensitivity=3.5, min_count=10, window=24, service=None, now=None):
    """Analyse la période et renvoie la série (pour le graphique) et la liste des incidents."""
    minutes = INTERVALS[interval]
    now = now or datetime.now(timezone.utc)
    end = now.replace(second=0, microsecond=0)
    end -= timedelta(minutes=end.minute % minutes) if minutes < 60 else timedelta(minutes=end.minute)
    start = end - timedelta(days=days) - timedelta(minutes=minutes * window)  # + historique pour la référence

    buckets = _histogram(start, end, minutes, service)
    values = [b["doc_count"] for b in buckets]
    scores = robust_scores(values, window)

    series, incidents, current = [], [], None
    for b, x, sc in zip(buckets, values, scores):
        if sc is None:
            continue  # historique servant seulement de référence
        med, scale, score = sc
        ts = datetime.fromtimestamp(b["key"] / 1000, tz=timezone.utc)
        anomaly = score >= sensitivity and x >= min_count
        series.append({"t": ts.isoformat(), "errors": x, "expected": round(med, 1),
                       "upper": round(med + sensitivity * scale, 1), "score": round(score, 2), "anomaly": anomaly})
        if anomaly:
            top_service = b["service"]["buckets"][0]["key"] if b["service"]["buckets"] else None
            top_message = b["message"]["buckets"][0]["key"] if b["message"]["buckets"] else None
            if current and current["_last"] == ts - timedelta(minutes=minutes):
                current["end"] = (ts + timedelta(minutes=minutes)).isoformat()
                current["errors"] += x
                current["_last"] = ts
                if x > current["peak"]:
                    current.update(peak=x, peak_at=ts.isoformat(), score=round(score, 2),
                                   service=top_service or current["service"], message=top_message or current["message"])
            else:
                current = {"start": ts.isoformat(), "end": (ts + timedelta(minutes=minutes)).isoformat(),
                           "errors": x, "peak": x, "peak_at": ts.isoformat(), "expected": round(med, 1),
                           "score": round(score, 2), "service": top_service, "message": top_message, "_last": ts}
                incidents.append(current)
        else:
            current = None

    for inc in incidents:
        inc.pop("_last", None)
        inc["severity"] = "critical" if inc["score"] >= 2 * sensitivity else "warning"
    incidents.sort(key=lambda i: i["start"], reverse=True)
    return {"interval": interval, "sensitivity": sensitivity, "min_count": min_count, "window": window,
            "series": series, "incidents": incidents}


def latest_is_anomalous(interval="5m", sensitivity=3.5, min_count=10, window=24, service=None, now=None):
    """Pour le worker : le dernier intervalle terminé est-il anormal ? Renvoie le point ou None."""
    minutes = INTERVALS[interval]
    # Analyse d'un seul intervalle (le dernier terminé) ; les « window » précédents servent de référence
    result = detect(days=minutes / 1440, interval=interval, sensitivity=sensitivity, min_count=min_count,
                    window=window, service=service, now=now)
    if not result["series"]:
        return None
    last = result["series"][-1]
    return last if last["anomaly"] else None

"""Import des fichiers de logs et suivi de leur indexation (US03 ; RM05 à RM11).

Le fichier validé est déposé dans uploads/<file_id>.<ext>. Logstash le détecte,
l'indexe et renseigne le champ file_id : on peut donc compter les logs indexés
pour chaque fichier et mettre à jour son statut dans MongoDB.
"""
import csv
import hashlib
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId
from flask import current_app

from ..extensions import db, es

# Colonnes attendues dans un CSV (ordre lu par le pipeline Logstash ecommerce-csv)
CSV_COLUMNS = ["timestamp", "level", "category", "event_type", "service", "message",
               "http_status", "response_time_ms", "order_id", "product_id", "product_name",
               "session_id", "user_id", "payment_method", "amount", "currency",
               "fraud_score", "client_ip"]
REQUIRED_FIELDS = ["timestamp", "level", "message"]  # RM07
LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
TXT_LINE = re.compile(r"^(\S+)\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+\[([^\]]+)\]\s+(.+)$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
PREVIEW_LINES = 10
MAX_REPORTED_ERRORS = 10
PARSE_FAILURE_TAGS = ["_csvparsefailure", "_jsonparsefailure", "_grokparsefailure", "_dateparsefailure"]
FAILED_AFTER = timedelta(minutes=10)
STABLE_AFTER = timedelta(seconds=60)


class FileValidationError(ValueError):
    def __init__(self, message, errors=None, status=400):
        super().__init__(message)
        self.errors = errors or []
        self.status = status


def _now():
    return datetime.now(timezone.utc)


def extension_of(filename):
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FileValidationError("Encodage non supporté : le fichier doit être en UTF-8.")


def _check_record(rec, where, errors):
    missing = [f for f in REQUIRED_FIELDS if not str(rec.get(f) or "").strip()]
    if missing:
        errors.append(f"{where} : champ(s) obligatoire(s) manquant(s) : {', '.join(missing)}")
    elif not ISO_DATE.match(str(rec["timestamp"])):
        errors.append(f"{where} : date invalide « {rec['timestamp']} » (format ISO 8601 attendu)")
    elif str(rec["level"]).upper() not in LEVELS:
        errors.append(f"{where} : niveau inconnu « {rec['level']} »")


def inspect_file(raw, ext, collect=None):
    """Valide le contenu (RM06, RM07) et renvoie (contenu_normalisé, nb_lignes, aperçu).

    Lève FileValidationError avec la liste des erreurs détectées (RM10).
    Si « collect » est une liste, chaque log valide y est ajouté (dict) pour calculer les métadonnées.
    """
    text = _decode(raw)
    if not text.strip():
        raise FileValidationError("Le fichier est vide.")
    errors, preview, content = [], [], raw

    if ext == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        header = [h.strip() for h in rows[0]]
        if header != CSV_COLUMNS:
            missing = [c for c in CSV_COLUMNS if c not in header]
            detail = f"colonnes manquantes : {', '.join(missing)}" if missing else "ordre des colonnes différent"
            raise FileValidationError(
                "En-tête CSV non conforme (" + detail + ").",
                [f"En-tête attendu : {','.join(CSV_COLUMNS)}"])
        data = [r for r in rows[1:] if any(c.strip() for c in r)]
        for i, row in enumerate(data, start=2):
            if len(row) != len(CSV_COLUMNS):
                errors.append(f"Ligne {i} : {len(row)} colonnes au lieu de {len(CSV_COLUMNS)}")
            else:
                rec = dict(zip(CSV_COLUMNS, row))
                _check_record(rec, f"Ligne {i}", errors)
                if collect is not None:
                    collect.append(rec)
            if len(errors) >= MAX_REPORTED_ERRORS:
                break
        preview = [header] + data[:PREVIEW_LINES]
        count = len(data)

    elif ext == "json":
        stripped = text.lstrip()
        if stripped.startswith("["):  # tableau JSON : converti en une ligne par objet pour Logstash
            try:
                records = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise FileValidationError(f"JSON invalide : {exc.msg} (ligne {exc.lineno})")
            if not all(isinstance(r, dict) for r in records):
                raise FileValidationError("Le tableau JSON doit contenir uniquement des objets.")
            lines = [(i, r) for i, r in enumerate(records, start=1)]
            content = ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n").encode("utf-8")
        else:
            lines = []
            for i, line in enumerate(text.splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if not isinstance(rec, dict):
                        raise ValueError
                    lines.append((i, rec))
                except ValueError:
                    errors.append(f"Ligne {i} : JSON invalide")
                if len(errors) >= MAX_REPORTED_ERRORS:
                    break
        for i, rec in lines:
            _check_record(rec, f"Ligne {i}", errors)
            if collect is not None:
                collect.append(rec)
            if len(errors) >= MAX_REPORTED_ERRORS:
                break
        keys = list(dict.fromkeys(k for _, r in lines[:PREVIEW_LINES] for k in r))
        preview = [keys] + [[str(r.get(k, "")) for k in keys] for _, r in lines[:PREVIEW_LINES]]
        count = len(lines)

    elif ext == "txt":
        parsed = []
        for i, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            m = TXT_LINE.match(line.strip())
            if not m or not ISO_DATE.match(m.group(1)):
                errors.append(f"Ligne {i} : format attendu « AAAA-MM-JJTHH:MM:SSZ NIVEAU [service] message »")
            else:
                parsed.append(list(m.groups()))
                if collect is not None:
                    collect.append(dict(zip(["timestamp", "level", "service", "message"], m.groups())))
            if len(errors) >= MAX_REPORTED_ERRORS:
                break
        preview = [["timestamp", "level", "service", "message"]] + parsed[:PREVIEW_LINES]
        count = len(parsed)
    else:
        raise FileValidationError("Format non supporté.")

    if errors:
        raise FileValidationError(f"{len(errors)} erreur(s) détectée(s) dans le fichier.", errors)
    if count == 0:
        raise FileValidationError("Aucun log trouvé dans le fichier.")
    return content, count, preview


def _parse_ts(value):
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _counts(records, field, top=None):
    out = {}
    for r in records:
        v = str(r.get(field) or "").strip()
        if v:
            out[v] = out.get(v, 0) + 1
    items = sorted(out.items(), key=lambda kv: -kv[1])
    return dict(items[:top] if top else items)


def _client_ip():
    from flask import request
    return (request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0]).strip()


def _user_agent():
    from flask import request
    return (request.user_agent.string or "")[:200]


def content_metadata(records, ext, columns):
    """Métadonnées décrivant le contenu du fichier, calculées à l'import et stockées dans MongoDB."""
    stamps = [t for t in (_parse_ts(r.get("timestamp")) for r in records) if t]
    start, end = (min(stamps), max(stamps)) if stamps else (None, None)
    levels = _counts([{**r, "level": str(r.get("level", "")).upper()} for r in records], "level")
    errors = levels.get("ERROR", 0) + levels.get("CRITICAL", 0)
    orders = [r for r in records if r.get("event_type") == "order_created"]
    revenue = 0.0
    for r in orders:
        try:
            revenue += float(r.get("amount") or 0)
        except (TypeError, ValueError):
            pass
    distinct = lambda f: len({r.get(f) for r in records if r.get(f)})
    return {
        "encoding": "UTF-8",
        "columns": columns,
        "period": {"start": start, "end": end,
                   "duration_hours": round((end - start).total_seconds() / 3600, 2) if stamps else None},
        "levels": levels,
        "errors": errors,
        "error_rate": round(100 * errors / len(records), 2) if records else 0.0,
        "categories": _counts(records, "category"),
        "services": _counts(records, "service"),
        "event_types": _counts(records, "event_type", top=10),
        "sessions": distinct("session_id"),
        "users": distinct("user_id"),
        "client_ips": distinct("client_ip"),
        "orders": len(orders),
        "revenue": round(revenue, 2),
    }


def save_upload(storage, user, force=False):
    """Valide puis enregistre un fichier envoyé par l'administrateur (US03)."""
    filename = os.path.basename(storage.filename or "")
    ext = extension_of(filename)
    allowed = current_app.config["ALLOWED_EXTENSIONS"]
    if ext not in allowed:
        raise FileValidationError(f"Extension « .{ext} » refusée. Formats acceptés : {', '.join(sorted(allowed))}.")
    raw = storage.read()
    max_bytes = current_app.config["MAX_CONTENT_LENGTH"]
    if len(raw) > max_bytes:
        raise FileValidationError(f"Fichier trop volumineux (max {max_bytes // 1024 // 1024} Mo).", status=413)

    records = []
    content, count, preview = inspect_file(raw, ext, collect=records)
    sha = hashlib.sha256(raw).hexdigest()
    previous = db().files.find_one({"sha256": sha})
    if previous and not force:
        when = previous["uploaded_at"]
        when = (when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when).astimezone(
            ZoneInfo(current_app.config["TIMEZONE"]))
        raise FileValidationError(
            f"Ce fichier a déjà été importé le {when:%d/%m/%Y à %H:%M} "
            f"(« {previous['original_name']} »). Ajoutez force=true pour le réimporter : "
            "les logs déjà présents ne seront pas dupliqués (RM11).", status=409)

    file_id = ObjectId()
    folder = current_app.config["UPLOAD_FOLDER"]
    incoming = os.path.join(folder, ".incoming")
    os.makedirs(incoming, exist_ok=True)
    tmp_path = os.path.join(incoming, f"{file_id}.part")
    final_path = os.path.join(folder, f"{file_id}.{ext}")
    with open(tmp_path, "wb") as fh:
        fh.write(content)
    os.replace(tmp_path, final_path)  # écriture atomique : Logstash ne voit jamais un fichier incomplet

    doc = {
        "_id": file_id,
        "original_name": filename,
        "stored_name": os.path.basename(final_path),
        "format": ext,
        "size_bytes": len(raw),
        "sha256": sha,
        "uploaded_by": user.id,
        "uploaded_at": _now(),
        "status": "pending",
        "expected_count": count,
        "logs_count": 0,
        "errors_count": 0,
        "status_message": "En attente de traitement par Logstash",
        "preview": preview,
        "last_change_at": _now(),
        # Métadonnées de l'envoi et du contenu (consultables dans MongoDB, collection « files »)
        "uploaded_by_email": user.email,
        "upload": {"client_ip": _client_ip(), "user_agent": _user_agent(), "mime_type": storage.mimetype or "",
                   "reimport": bool(previous)},
        "metadata": content_metadata(records, ext, preview[0] if preview else []),
    }
    db().files.insert_one(doc)
    return doc


def refresh_status(doc):
    """Met à jour le statut d'un fichier en comptant ses logs dans Elasticsearch (SCRUM-37)."""
    if doc["status"] in ("indexed", "failed"):
        return doc
    idx = current_app.config["LOGS_INDEX_PATTERN"]
    fid = str(doc["_id"])
    try:
        count = es().count(index=idx, query={"term": {"file_id": fid}})["count"]
        errors = es().count(index=idx, query={"bool": {"filter": [
            {"term": {"file_id": fid}}, {"terms": {"tags": PARSE_FAILURE_TAGS}}]}})["count"]
    except Exception as exc:
        current_app.logger.warning("Statut du fichier %s non mis à jour : %s", fid, exc)
        return doc

    now = _now()
    uploaded = doc["uploaded_at"].replace(tzinfo=timezone.utc) if doc["uploaded_at"].tzinfo is None else doc["uploaded_at"]
    last_change = doc.get("last_change_at", uploaded)
    last_change = last_change.replace(tzinfo=timezone.utc) if last_change.tzinfo is None else last_change
    update = {"logs_count": count, "errors_count": errors}
    if count != doc.get("logs_count"):
        update["last_change_at"] = now
        last_change = now

    if count >= doc["expected_count"]:
        update.update(status="indexed", status_message="Tous les logs sont indexés", indexed_at=now)
    elif count > 0 and now - last_change > STABLE_AFTER:
        dup = doc["expected_count"] - count
        update.update(status="indexed", indexed_at=now,
                      status_message=f"Indexé ; {dup} ligne(s) identique(s) à des logs existants ignorée(s) (RM11)")
    elif count > 0:
        update.update(status="processing", status_message=f"{count} / {doc['expected_count']} logs indexés")
    elif now - uploaded > FAILED_AFTER:
        update.update(status="failed", status_message="Aucun log indexé après 10 minutes : vérifier les logs Logstash")

    db().files.update_one({"_id": doc["_id"]}, {"$set": update})
    doc.update(update)
    return doc


def list_files(status=None, page=1, size=20):
    query = {"status": status} if status else {}
    total = db().files.count_documents(query)
    docs = list(db().files.find(query, {"preview": 0}).sort("uploaded_at", -1).skip((page - 1) * size).limit(size))
    return total, [refresh_status(d) for d in docs]


def get_file(file_id):
    try:
        doc = db().files.find_one({"_id": ObjectId(file_id)})
    except (InvalidId, TypeError):
        return None
    return refresh_status(doc) if doc else None


def get_file_doc(file_id):
    try:
        return db().files.find_one({"_id": ObjectId(file_id)})
    except (InvalidId, TypeError):
        return None


def stream_snapshot(doc):
    """État instantané de l'indexation d'un fichier, envoyé en continu par le WebSocket /ws/files/<id>.

    - indexed : logs du fichier déjà présents dans Elasticsearch ;
    - levels : répartition par niveau des logs déjà indexés ;
    - timeline : histogramme des logs par date (la « forme » du fichier apparaît au fil de l'indexation).
    """
    idx = current_app.config["LOGS_INDEX_PATTERN"]
    fid = str(doc["_id"])
    try:
        # L'index se rafraîchit toutes les 5 s : on force un rafraîchissement pour un affichage fluide
        es().indices.refresh(index=idx)
    except Exception:
        pass
    res = es().search(
        index=idx, size=0, track_total_hits=True,
        query={"term": {"file_id": fid}},
        aggs={
            "levels": {"terms": {"field": "level", "size": 5}},
            "timeline": {"auto_date_histogram": {"field": "@timestamp", "buckets": 40,
                                                 "time_zone": current_app.config["TIMEZONE"]},
                         "aggs": {"errors": {"filter": {"terms": {"level": ["ERROR", "CRITICAL"]}}}}},
        },
    )
    total = res.get("hits", {}).get("total", {})
    aggs = res.get("aggregations", {})
    return {
        "indexed": total.get("value", 0) if isinstance(total, dict) else int(total or 0),
        "expected": doc["expected_count"],
        "levels": {b["key"]: b["doc_count"] for b in aggs.get("levels", {}).get("buckets", [])},
        "timeline": [{"t": b["key"], "count": b["doc_count"], "errors": b.get("errors", {}).get("doc_count", 0)}
                     for b in aggs.get("timeline", {}).get("buckets", [])],
    }

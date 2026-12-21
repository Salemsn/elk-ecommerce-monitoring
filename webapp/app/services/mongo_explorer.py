"""Explorateur MongoDB : requêtes de recherche en lecture seule sur les collections de l'application.

Deux modes, comme la barre de recherche des logs :
- recherche simple : un texte cherché (sans tenir compte des majuscules) dans les champs principaux ;
- filtre MongoDB : un filtre au format JSON / mongosh, ex. { status: "indexed", size_bytes: { $gt: 1000000 } }.
Option « regrouper par » : compte les documents par valeur d'un champ (pipeline d'agrégation $match + $group).

Sécurité : administrateur uniquement, liste blanche de collections, lecture seule (find / aggregate),
opérateurs exécutant du code interdits ($where, $function, $accumulator), mots de passe jamais renvoyés,
200 résultats maximum et 3 s maximum par requête.
"""
import json
import re
import time

from bson import json_util
from bson.json_util import JSONOptions, JSONMode

from ..extensions import db

COLLECTIONS = {
    "files": {"label": "Fichiers importés", "text": ["original_name", "format", "status", "status_message", "uploaded_by_email"],
              "sort": "uploaded_at"},
    "users": {"label": "Comptes utilisateurs", "text": ["email", "full_name", "role"], "sort": "created_at"},
    "search_history": {"label": "Historique des recherches", "text": ["query"], "sort": "executed_at"},
    "alerts": {"label": "Alertes déclenchées", "text": ["rule_name", "message", "severity", "type"], "sort": "triggered_at"},
    "alert_rules": {"label": "Règles d'alerte", "text": ["name", "type", "severity"], "sort": "created_at"},
}
HIDDEN = {"users": {"password_hash": 0}, "files": {"preview": 0}}   # jamais renvoyés / trop volumineux
FORBIDDEN = {"$where", "$function", "$accumulator"}
MAX_LIMIT = 200
FIELD_RE = re.compile(r"^[A-Za-z_][\w.]{0,80}$")
_OUT = JSONOptions(json_mode=JSONMode.RELAXED)


class QueryError(Exception):
    pass


def parse_json(text, what="filtre"):
    """Accepte le JSON strict et l'écriture mongosh : { status: 'indexed' } → {"status": "indexed"}."""
    text = (text or "").strip()
    if not text:
        return {}
    # Écritures mongosh : ISODate("…") / new Date("…") → {"$date": "…"} ; ObjectId("…") → {"$oid": "…"}
    text = re.sub(r"""(?:ISODate|new\s+Date)\(\s*["']([^"']+)["']\s*\)""", r'{"$date": "\1"}', text)
    text = re.sub(r"""ObjectId\(\s*["']([0-9a-fA-F]{24})["']\s*\)""", r'{"$oid": "\1"}', text)
    try:
        value = json_util.loads(text)
    except Exception:
        relaxed = re.sub(r"'([^'\\]*)'", r'"\1"', text)                          # 'texte' → "texte"
        relaxed = re.sub(r'([{,]\s*)(\$?[A-Za-z_][\w.$]*)\s*:', r'\1"\2":', relaxed)  # clé → "clé"
        try:
            value = json_util.loads(relaxed)
        except Exception as exc:
            raise QueryError(f"{what} invalide : {exc}") from None
    if not isinstance(value, dict):
        raise QueryError(f"Le {what} doit être un objet {{ … }}")
    _check_operators(value)
    return value


def _check_operators(value):
    if isinstance(value, dict):
        for key, sub in value.items():
            if key in FORBIDDEN:
                raise QueryError(f"Opérateur interdit : {key} (exécution de code)")
            _check_operators(sub)
    elif isinstance(value, list):
        for sub in value:
            _check_operators(sub)


def text_filter(collection, text):
    """Recherche simple : chaque mot doit apparaître dans au moins un des champs principaux."""
    fields = COLLECTIONS[collection]["text"]
    words = [w for w in (text or "").split() if w]
    if not words:
        return {}
    return {"$and": [{"$or": [{f: {"$regex": re.escape(w), "$options": "i"}} for f in fields]} for w in words]}


def _plain(docs):
    """Documents BSON → JSON lisible (ObjectId → {"$oid"}, dates → {"$date": "…Z"})."""
    return json.loads(json_util.dumps(docs, json_options=_OUT))


def shell_command(collection, flt, projection, sort, limit, group_by):
    f = json_util.dumps(flt, json_options=_OUT)
    if group_by:
        return (f'db.{collection}.aggregate([{{ $match: {f} }}, '
                f'{{ $group: {{ _id: "${group_by}", n: {{ $sum: 1 }} }} }}, {{ $sort: {{ n: -1 }} }}])')
    cmd = f"db.{collection}.find({f}" + (f", {json.dumps(projection)}" if projection else "") + ")"
    if sort:
        cmd += f".sort({json.dumps(sort)})"
    return cmd + f".limit({limit})"


def run_query(collection, mode="text", text="", filter_text="", projection_text="", sort_field=None,
              sort_order=-1, limit=50, group_by=None):
    if collection not in COLLECTIONS:
        raise QueryError(f"Collection non autorisée : {collection}")
    flt = text_filter(collection, text) if mode == "text" else parse_json(filter_text)
    projection = parse_json(projection_text, "projection") if projection_text else {}
    for field in projection:
        if not FIELD_RE.match(field):
            raise QueryError(f"Champ de projection invalide : {field}")
    if any(v not in (0, 1, True, False) for v in projection.values()):
        raise QueryError("Projection : utilisez 1 (afficher) ou 0 (masquer)")
    limit = max(1, min(int(limit or 50), MAX_LIMIT))
    sort_field = sort_field or COLLECTIONS[collection]["sort"]
    if not FIELD_RE.match(sort_field):
        raise QueryError("Champ de tri invalide")
    if group_by and not FIELD_RE.match(group_by):
        raise QueryError("Champ de regroupement invalide")

    coll = db()[collection]
    hidden = HIDDEN.get(collection, {})
    started = time.perf_counter()
    try:
        total = coll.count_documents(flt, maxTimeMS=3000)
        if group_by:
            groups = list(coll.aggregate([
                {"$match": flt},
                {"$group": {"_id": f"${group_by}", "n": {"$sum": 1}}},
                {"$sort": {"n": -1}}, {"$limit": 50},
            ], maxTimeMS=3000))
            results = []
        else:
            groups = None
            if projection and all(projection.values()):            # mode inclusion : on retire quand même les champs cachés
                proj = {k: v for k, v in projection.items() if k not in hidden}
            else:
                proj = {**projection, **hidden} or None
            cursor = coll.find(flt, proj).sort(sort_field, -1 if int(sort_order) < 0 else 1).limit(limit)
            results = list(cursor.max_time_ms(3000)) if hasattr(cursor, "max_time_ms") else list(cursor)
    except QueryError:
        raise
    except Exception as exc:
        raise QueryError(f"Erreur MongoDB : {exc}") from None
    return {
        "collection": collection,
        "filter": _plain(flt),
        "total": total,
        "returned": len(results),
        "took_ms": round(1000 * (time.perf_counter() - started), 1),
        "command": shell_command(collection, flt, projection, {sort_field: -1 if int(sort_order) < 0 else 1},
                                 limit, group_by),
        "results": _plain(results),
        "groups": _plain(groups) if groups is not None else None,
    }


def collections_overview():
    out = []
    for name, meta in COLLECTIONS.items():
        sample = db()[name].find_one({}, HIDDEN.get(name)) or {}
        out.append({"name": name, "label": meta["label"], "count": db()[name].estimated_document_count(),
                    "fields": sorted(sample.keys()), "text_fields": meta["text"], "default_sort": meta["sort"]})
    return out

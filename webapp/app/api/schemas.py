"""Schémas marshmallow : validation des paramètres et documentation OpenAPI."""
from datetime import datetime, timezone

from flask_smorest.fields import Upload
from marshmallow import Schema, fields, validate

from ..models import CATEGORIES, ROLES
from ..services.search import SORTABLE

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
FILE_STATUSES = ["pending", "processing", "indexed", "failed"]


class ErrorSchema(Schema):
    code = fields.Int()
    status = fields.Str()
    message = fields.Str()
    errors = fields.Raw()


# ---------- Authentification ----------
class LoginSchema(Schema):
    email = fields.Email(required=True, metadata={"example": "admin@ecommerce.tn"})
    password = fields.Str(required=True, load_only=True, metadata={"example": "Admin@2026"})


class UserSchema(Schema):
    id = fields.Function(lambda d: str(d["_id"]), dump_only=True)
    email = fields.Email()
    full_name = fields.Str()
    role = fields.Str()
    allowed_categories = fields.List(fields.Str())
    is_active = fields.Bool()
    created_at = fields.DateTime()
    last_login = fields.DateTime(allow_none=True)


class UserCreateSchema(Schema):
    email = fields.Email(required=True, metadata={"example": "client@boutique.tn"})
    password = fields.Str(required=True, load_only=True, validate=validate.Length(min=8),
                          metadata={"example": "Client@2026"})
    full_name = fields.Str(load_default="", metadata={"example": "Boutique Carthage"})
    role = fields.Str(load_default="client", validate=validate.OneOf(ROLES))
    allowed_categories = fields.List(fields.Str(validate=validate.OneOf(CATEGORIES)), load_default=None,
                                     metadata={"example": ["transaction", "comportement"]})


class UserUpdateSchema(Schema):
    full_name = fields.Str()
    password = fields.Str(load_only=True, validate=validate.Length(min=8))
    is_active = fields.Bool()
    allowed_categories = fields.List(fields.Str(validate=validate.OneOf(CATEGORIES)))


# ---------- Logs ----------
class LogQuerySchema(Schema):
    q = fields.Str(metadata={"description": "Recherche plein texte (message, n° de commande, produit…)",
                             "example": "timeout"})
    level = fields.List(fields.Str(validate=validate.OneOf(LEVELS)),
                        metadata={"description": "Un ou plusieurs niveaux (paramètre répétable)"})
    service = fields.Str(metadata={"example": "payment"})
    category = fields.Str(validate=validate.OneOf(CATEGORIES))
    event_type = fields.Str(metadata={"example": "payment_failed"})
    payment_method = fields.Str()
    file_id = fields.Str(metadata={"description": "Logs d'un fichier importé"})
    date_from = fields.AwareDateTime(default_timezone=timezone.utc, metadata={"example": "2026-11-01T00:00:00Z"})
    date_to = fields.AwareDateTime(default_timezone=timezone.utc, metadata={"example": "2026-11-30T23:59:59Z"})
    page = fields.Int(load_default=1, validate=validate.Range(min=1))
    size = fields.Int(load_default=50, validate=validate.Range(min=1, max=100))
    sort = fields.Str(load_default="@timestamp", validate=validate.OneOf(SORTABLE))
    order = fields.Str(load_default="desc", validate=validate.OneOf(["asc", "desc"]))
    format = fields.Str(load_default="json", validate=validate.OneOf(["json", "csv"]),
                        metadata={"description": "json : résultats paginés ; csv : téléchargement des résultats "
                                                 "(10 000 lignes max, page et size ignorés)"})


class GeoSchema(Schema):
    country_name = fields.Str()
    city_name = fields.Str()
    location = fields.Dict()


class LogSchema(Schema):
    id = fields.Str()
    index = fields.Str()
    timestamp = fields.Str()
    level = fields.Str()
    category = fields.Str()
    event_type = fields.Str()
    service = fields.Str()
    message = fields.Str()
    http_status = fields.Int()
    response_time_ms = fields.Float()
    order_id = fields.Str()
    product_id = fields.Str()
    product_name = fields.Str()
    session_id = fields.Str()
    user_id = fields.Str()
    payment_method = fields.Str()
    amount = fields.Float()
    currency = fields.Str()
    fraud_score = fields.Float()
    client_ip = fields.Str()
    geo = fields.Nested(GeoSchema)
    tags = fields.List(fields.Str())
    file_id = fields.Str()
    source_file = fields.Str()


class LogPageSchema(Schema):
    total = fields.Int()
    page = fields.Int()
    size = fields.Int()
    pages = fields.Int()
    took_ms = fields.Int()
    cached = fields.Bool(metadata={"description": "true si le résultat vient du cache Redis"})
    expansions = fields.List(fields.Dict(), metadata={
        "description": "Mots étendus par la recherche plein texte (synonymes français/anglais, fautes de frappe)"})
    results = fields.List(fields.Nested(LogSchema))


class HistorySchema(Schema):
    id = fields.Function(lambda d: str(d["_id"]))
    query = fields.Str()
    filters = fields.Dict()
    results_count = fields.Int()
    executed_at = fields.DateTime()


# ---------- Fichiers ----------
class UploadSchema(Schema):
    file = Upload(required=True, metadata={"description": "Fichier CSV, JSON ou TXT"})


class UploadQuerySchema(Schema):
    force = fields.Bool(load_default=False, metadata={"description": "Réimporter un fichier déjà importé"})


class FileSchema(Schema):
    id = fields.Function(lambda d: str(d["_id"]))
    original_name = fields.Str()
    format = fields.Str()
    size_bytes = fields.Int()
    sha256 = fields.Str()
    uploaded_by = fields.Str()
    uploaded_at = fields.DateTime()
    status = fields.Str(metadata={"enum": FILE_STATUSES})
    status_message = fields.Str()
    expected_count = fields.Int()
    logs_count = fields.Int()
    errors_count = fields.Int()
    indexed_at = fields.DateTime()
    uploaded_by_email = fields.Str()
    upload = fields.Dict(metadata={"description": "Adresse IP, navigateur, type MIME, réimport"})
    metadata = fields.Method("dump_metadata",
                             metadata={"description": "Contenu : période, niveaux, services, sessions, commandes…"})
    preview = fields.List(fields.List(fields.Str()))

    def dump_metadata(self, doc):
        def iso(v):
            if isinstance(v, datetime):
                v = v if v.tzinfo else v.replace(tzinfo=timezone.utc)
                return v.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            if isinstance(v, dict):
                return {k: iso(x) for k, x in v.items()}
            return v
        return iso(doc.get("metadata"))


class FileSummarySchema(FileSchema):
    class Meta:
        exclude = ("preview",)


class FileListQuerySchema(Schema):
    status = fields.Str(validate=validate.OneOf(FILE_STATUSES))
    page = fields.Int(load_default=1, validate=validate.Range(min=1))
    size = fields.Int(load_default=20, validate=validate.Range(min=1, max=100))


class FilePageSchema(Schema):
    total = fields.Int()
    page = fields.Int()
    size = fields.Int()
    results = fields.List(fields.Nested(FileSummarySchema))


# ---------- Statistiques ----------
class SummarySchema(Schema):
    total_logs = fields.Int()
    logs_today = fields.Int()
    errors = fields.Int()
    files_imported = fields.Int()
    cached = fields.Bool()


class TimelineQuerySchema(Schema):
    interval = fields.Str(load_default="day", validate=validate.OneOf(["hour", "day"]))
    days = fields.Int(load_default=30, validate=validate.Range(min=1, max=365))


class BucketSchema(Schema):
    key = fields.Str()
    count = fields.Int()


class TimelinePointSchema(Schema):
    date = fields.Str()
    logs = fields.Int()
    errors = fields.Int()


class TimelineSchema(Schema):
    interval = fields.Str()
    cached = fields.Bool()
    points = fields.List(fields.Nested(TimelinePointSchema))


class BreakdownSchema(Schema):
    levels = fields.List(fields.Nested(BucketSchema))
    categories = fields.List(fields.Nested(BucketSchema))
    services = fields.List(fields.Nested(BucketSchema))
    top_errors = fields.List(fields.Nested(BucketSchema))
    cached = fields.Bool()


class BusinessQuerySchema(Schema):
    days = fields.Int(load_default=30, validate=validate.OneOf([7, 30, 90, 365]),
                      metadata={"description": "Période : 7, 30, 90 ou 365 derniers jours"})


class BusinessSchema(Schema):
    days = fields.Int()
    visits = fields.Int(metadata={"description": "Sessions ayant vu au moins une page"})
    orders = fields.Int()
    revenue = fields.Float(metadata={"description": "Chiffre d'affaires (TND)"})
    conversion_rate = fields.Float(metadata={"description": "Commandes / visites (%)"})
    average_basket = fields.Float(metadata={"description": "Panier moyen (TND)"})
    cart_abandonment_rate = fields.Float(metadata={"description": "Paniers abandonnés / ajouts au panier (%)"})
    payment_failure_rate = fields.Float()
    avg_payment_ms = fields.Int(metadata={"description": "Temps moyen de traitement d'un paiement (ms)"})
    orders_by_hour = fields.List(fields.Int(), metadata={"description": "Commandes par heure de la journée (0 à 23 h)"})
    orders_by_day = fields.List(fields.Dict())
    payment_methods = fields.List(fields.Nested(BucketSchema))
    funnel = fields.List(fields.Dict())
    cached = fields.Bool()


# ---------- Alertes (module G) ----------
SEVERITIES = ["info", "warning", "critical"]
ANOMALY_INTERVALS = ["5m", "15m", "1h"]


class AlertRuleFiltersSchema(Schema):
    level = fields.List(fields.Str(validate=validate.OneOf(LEVELS)), metadata={"example": ["ERROR", "CRITICAL"]})
    service = fields.Str(metadata={"example": "payment"})
    category = fields.Str(validate=validate.OneOf(CATEGORIES))
    event_type = fields.Str(metadata={"example": "payment_failed"})
    q = fields.Str(metadata={"description": "Mots à chercher dans le message", "example": "timeout"})


class AlertRuleCreateSchema(Schema):
    name = fields.Str(required=True, validate=validate.Length(min=3, max=100),
                      metadata={"example": "Pic d'erreurs de paiement"})
    type = fields.Str(load_default="threshold", validate=validate.OneOf(["threshold", "anomaly"]),
                      metadata={"description": "threshold = seuil sur une fenêtre ; anomaly = pic anormal d'erreurs"})
    severity = fields.Str(load_default="warning", validate=validate.OneOf(SEVERITIES))
    enabled = fields.Bool(load_default=True)
    filters = fields.Nested(AlertRuleFiltersSchema, load_default=dict)
    window_minutes = fields.Int(load_default=5, validate=validate.Range(1, 1440),
                                metadata={"description": "Fenêtre de temps (règle seuil)"})
    threshold = fields.Int(load_default=10, validate=validate.Range(1, 1_000_000),
                           metadata={"description": "Nombre de logs déclenchant l'alerte (règle seuil)"})
    interval = fields.Str(load_default="5m", validate=validate.OneOf(ANOMALY_INTERVALS),
                          metadata={"description": "Taille des intervalles analysés (règle anomalie)"})
    sensitivity = fields.Float(load_default=3.5, validate=validate.Range(1, 20),
                               metadata={"description": "Score robuste minimal (règle anomalie)"})
    min_count = fields.Int(load_default=10, validate=validate.Range(1, 100_000),
                           metadata={"description": "Nombre minimal d'erreurs pour parler d'anomalie"})
    cooldown_minutes = fields.Int(load_default=15, validate=validate.Range(0, 1440),
                                  metadata={"description": "Délai de silence après un déclenchement"})
    webhook_url = fields.Str(load_default="", validate=validate.Regexp(r"^(https?://.+)?$", error="URL http(s) attendue"),
                             metadata={"description": "Webhook Discord ou Slack (facultatif)"})
    email = fields.Str(load_default="", validate=validate.Regexp(r"^([^@\s]+@[^@\s]+\.[^@\s]+)?$", error="E-mail invalide"),
                       metadata={"description": "Destinataire e-mail (facultatif, SMTP requis)"})


class AlertRuleUpdateSchema(Schema):
    """Modification partielle : seuls les champs envoyés sont changés (pas de valeurs par défaut)."""
    name = fields.Str(validate=validate.Length(min=3, max=100))
    type = fields.Str(validate=validate.OneOf(["threshold", "anomaly"]))
    severity = fields.Str(validate=validate.OneOf(SEVERITIES))
    enabled = fields.Bool()
    filters = fields.Nested(AlertRuleFiltersSchema)
    window_minutes = fields.Int(validate=validate.Range(1, 1440))
    threshold = fields.Int(validate=validate.Range(1, 1_000_000))
    interval = fields.Str(validate=validate.OneOf(ANOMALY_INTERVALS))
    sensitivity = fields.Float(validate=validate.Range(1, 20))
    min_count = fields.Int(validate=validate.Range(1, 100_000))
    cooldown_minutes = fields.Int(validate=validate.Range(0, 1440))
    webhook_url = fields.Str(validate=validate.Regexp(r"^(https?://.+)?$", error="URL http(s) attendue"))
    email = fields.Str(validate=validate.Regexp(r"^([^@\s]+@[^@\s]+\.[^@\s]+)?$", error="E-mail invalide"))


class AlertRuleSchema(Schema):
    id = fields.Function(lambda d: str(d["_id"]), dump_only=True)
    name = fields.Str()
    type = fields.Str()
    severity = fields.Str()
    enabled = fields.Bool()
    filters = fields.Dict()
    window_minutes = fields.Int()
    threshold = fields.Int()
    interval = fields.Str()
    sensitivity = fields.Float()
    min_count = fields.Int()
    cooldown_minutes = fields.Int()
    webhook_url = fields.Str()
    email = fields.Str()
    created_at = fields.DateTime()
    last_checked_at = fields.DateTime(allow_none=True)
    last_triggered_at = fields.DateTime(allow_none=True)
    last_value = fields.Int(allow_none=True)


class AlertSchema(Schema):
    id = fields.Function(lambda d: str(d["_id"]), dump_only=True)
    rule_id = fields.Function(lambda d: str(d["rule_id"]))
    rule_name = fields.Str()
    type = fields.Str()
    severity = fields.Str()
    message = fields.Str()
    value = fields.Int(allow_none=True)
    link = fields.Str(metadata={"description": "Lien vers les logs concernés"})
    triggered_at = fields.DateTime()
    acknowledged = fields.Bool()
    acknowledged_at = fields.DateTime(allow_none=True)
    acknowledged_by = fields.Str(allow_none=True)
    notifications = fields.List(fields.Dict())


class AlertQuerySchema(Schema):
    status = fields.Str(load_default="all", validate=validate.OneOf(["all", "open", "acknowledged"]))
    severity = fields.Str(validate=validate.OneOf(SEVERITIES))


class AlertListSchema(Schema):
    open = fields.Int(metadata={"description": "Nombre d'alertes non acquittées"})
    alerts = fields.List(fields.Nested(AlertSchema))


class RuleTestSchema(Schema):
    triggered = fields.Bool()
    value = fields.Int(allow_none=True)
    message = fields.Str()
    link = fields.Str()


class CheckReportSchema(Schema):
    checked = fields.Int()
    triggered = fields.Int()
    report = fields.List(fields.Dict())


# ---------- Anomalies, erreurs fréquentes, abandons ----------
class AnomalyQuerySchema(Schema):
    days = fields.Int(load_default=30, validate=validate.OneOf([1, 7, 30, 90]))
    interval = fields.Str(load_default="1h", validate=validate.OneOf(ANOMALY_INTERVALS))
    sensitivity = fields.Float(load_default=3.5, validate=validate.Range(1, 20))
    min_count = fields.Int(load_default=10, validate=validate.Range(1, 100_000))
    service = fields.Str()


class AnomalyResultSchema(Schema):
    interval = fields.Str()
    sensitivity = fields.Float()
    min_count = fields.Int()
    window = fields.Int(metadata={"description": "Nombre d'intervalles précédents servant de référence"})
    series = fields.List(fields.Dict(), metadata={"description": "Erreurs, valeur attendue, seuil et score par intervalle"})
    incidents = fields.List(fields.Dict(), metadata={"description": "Pics anormaux regroupés"})


class ErrorsQuerySchema(Schema):
    days = fields.Int(load_default=7, validate=validate.OneOf([1, 7, 30]))


class ErrorsSchema(Schema):
    days = fields.Int()
    total_errors = fields.Int()
    previous_total = fields.Int()
    errors = fields.List(fields.Dict())
    by_service = fields.List(fields.Dict())
    cached = fields.Bool()


class AbandonmentSchema(Schema):
    days = fields.Int()
    abandons = fields.Int()
    adds_to_cart = fields.Int()
    abandonment_rate = fields.Float()
    lost_revenue = fields.Float(metadata={"description": "Valeur des paniers abandonnés (TND)"})
    average_abandoned_cart = fields.Float()
    peak_hour = fields.Int(allow_none=True)
    by_hour = fields.List(fields.Int())
    by_day = fields.List(fields.Dict())
    products = fields.List(fields.Dict())
    countries = fields.List(fields.Dict())
    cached = fields.Bool()


# ---------- Requêtes MongoDB (lecture seule) ----------
class MongoQuerySchema(Schema):
    collection = fields.Str(required=True, validate=validate.OneOf(
        ["files", "users", "search_history", "alerts", "alert_rules"]), metadata={"example": "files"})
    mode = fields.Str(load_default="text", validate=validate.OneOf(["text", "json"]),
                      metadata={"description": "text = recherche simple ; json = filtre MongoDB"})
    text = fields.Str(load_default="", metadata={"example": "csv indexed"})
    filter = fields.Str(load_default="", metadata={"example": '{ status: "indexed", size_bytes: { $gt: 1000000 } }'})
    projection = fields.Str(load_default="", metadata={"example": "{ original_name: 1, status: 1 }"})
    sort_field = fields.Str(load_default=None, allow_none=True)
    sort_order = fields.Int(load_default=-1, validate=validate.OneOf([-1, 1]))
    limit = fields.Int(load_default=50, validate=validate.Range(1, 200))
    group_by = fields.Str(load_default=None, allow_none=True, metadata={"example": "status"})


class MongoResultSchema(Schema):
    collection = fields.Str()
    filter = fields.Raw()
    total = fields.Int(metadata={"description": "Documents correspondant au filtre"})
    returned = fields.Int()
    took_ms = fields.Float()
    command = fields.Str(metadata={"description": "Commande mongosh équivalente"})
    results = fields.List(fields.Raw())
    groups = fields.List(fields.Raw(), allow_none=True)

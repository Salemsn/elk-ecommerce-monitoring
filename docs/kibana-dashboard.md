# Dashboard Kibana « E-commerce — Supervision » (SCRUM-53)

Kibana : http://localhost:5601 — prérequis : `bash kibana/setup-kibana.sh` (crée la vue de données « Logs e-commerce »).

## Visualisations (Lens : *Dashboards → Create dashboard → Create visualization*)

| # | Titre | Type | Configuration |
|---|---|---|---|
| 1 | Logs indexés | Metric | Count of records |
| 2 | Logs par jour et par niveau | Bar vertical stacked | X : `@timestamp` · Y : Count · Breakdown : `level` |
| 3 | Top 10 des erreurs | Table | Rows : `message.raw` (top 10) · Metric : Count · filtre `level : "ERROR" or level : "CRITICAL"` |
| 4 | Répartition par catégorie | Donut | Slice by : `category` · Size : Count |
| 5 | Erreurs par service | Bar horizontal | Y : `service` · X : Count · même filtre que (3) |
| 6 | Chiffre d'affaires (TND) | Metric | Formule `sum(amount)`, filtre `event_type : "order_created"` |

Pistes d'enrichissement : taux d'erreurs (formule `count(kql='level : "ERROR" or level : "CRITICAL"') / count()`),
temps de réponse moyen par service (Line, Average of `response_time_ms`), carte des clients (Maps, champ `geo.location`).

Période du dashboard : **Last 30 days** (cocher *Store time with dashboard* à l'enregistrement).
Nom : **E-commerce — Supervision**.

## Export (livrable)

1. *Stack Management → Saved objects*.
2. Cocher **E-commerce — Supervision** → **Export** (laisser *Include related objects* coché).
3. Enregistrer le fichier sous `kibana/dashboard-ecommerce.ndjson` dans le projet, puis `git add` / `commit` / `push`.

## Réimport (nouvelle machine)

`bash kibana/setup-kibana.sh` recrée la vue de données et réimporte automatiquement `kibana/dashboard-ecommerce.ndjson`.

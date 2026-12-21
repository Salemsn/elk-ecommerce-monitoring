# E-Commerce Log Monitoring and Analytics Platform

Plateforme de collecte, d'indexation, de recherche et de visualisation des logs d'un site e-commerce
(mini-projet Big Data — Scénario A).

**Stack :** Elasticsearch 8 · Logstash 8 · Kibana 8 · MongoDB 7 · Redis 7 · Flask 3 · Docker Compose

> État : **semaine 1 — analyse et conception.** L'application affiche une page « Hello World » ;
> les fonctionnalités sont développées sprint par sprint (voir le backlog Jira).

## Architecture

![Architecture C4 — conteneurs](docs/diagrammes/C4_Conteneurs.png)

| Service | Rôle | Port |
|---|---|---|
| `webapp` | Application Flask (pages web + API REST) | 8000 |
| `alert-worker` | Évaluation périodique des règles d'alerte | — |
| `elasticsearch` | Indexation et recherche des logs | 9200 |
| `logstash` | Ingestion des fichiers CSV / JSON | 9600 |
| `kibana` | Dashboards | 5601 |
| `mongodb` | Utilisateurs, fichiers, historique, alertes | 27017 |
| `redis` | Cache, sessions, file d'attente | 6379 |

Documentation de conception : [`docs/`](docs/) (cas d'utilisation, C4, déploiement, séquences,
[modèle de données](docs/modele-donnees.md), maquettes).

## Prérequis

- Docker 24+ et Docker Compose 2+
- 4 Go de RAM disponibles pour Docker (Elasticsearch en utilise 1 Go)

## Démarrage

```bash
git clone https://github.com/<votre-compte>/elk-ecommerce-monitoring.git
cd elk-ecommerce-monitoring
cp .env.example .env          # puis adapter les mots de passe
docker compose up -d --build
```

Le premier démarrage télécharge les images (environ 3 Go) : compter 5 à 10 minutes.

## Vérifier que tout fonctionne

```bash
docker compose ps                       # tous les services « running » / « healthy »
curl http://localhost:9200              # Elasticsearch répond
curl http://localhost:8000/health       # {"status": "healthy"}
```

- Application : http://localhost:8000
- Kibana : http://localhost:5601

## Générer et ingérer des logs e-commerce

Le générateur (`scripts/generate_logs.py`, Faker) produit des événements réalistes : navigation,
paniers, paiements, commandes, erreurs applicatives, lenteurs, sécurité, avec quelques pics
d'erreurs de paiement pour tester les alertes.

```bash
docker compose run --rm generator --count 20000 --days 30 --out uploads
```

Les fichiers CSV et JSON sont écrits dans `uploads/`. Logstash les détecte en quelques secondes
(un pipeline par format, voir `logstash/config/pipelines.yml`) et les indexe dans
`logs-ecommerce-AAAA.MM` :

```bash
curl "http://localhost:9200/_cat/indices/logs-ecommerce-*?v"
curl "http://localhost:9200/logs-ecommerce-*/_count"
```

Traitements Logstash : parsing CSV / JSON, date (`@timestamp`), géolocalisation de l'IP,
tags par catégorie, tag `suspicious` (score de fraude > 0,7), identifiant SHA-256 pour éviter
les doublons en cas de réimport. Des fichiers d'exemple sont fournis dans `data/sample/`.

> Sécurité Elasticsearch désactivée volontairement (environnement de développement local).
> Projet testé avec Docker 20.10 et Docker Compose 2.12.

## Application et API REST

- Connexion : http://localhost:8000/login. Un administrateur est créé au premier démarrage avec
  `ADMIN_EMAIL` / `ADMIN_PASSWORD` du fichier `.env` (par défaut `admin@ecommerce.tn` / `Admin@2026`,
  à changer).
- **Documentation interactive (Swagger UI)** : http://localhost:8000/api/docs. Spécification OpenAPI :
  http://localhost:8000/api/openapi.json (copie dans `docs/openapi.json`).

| Méthode | Route | Rôle | Description |
|---|---|---|---|
| POST | `/api/v1/auth/login`, `/logout` · GET `/me` | tous | Session stockée dans Redis |
| GET | `/api/v1/logs` | tous | Recherche plein texte + filtres (niveau, service, catégorie, dates), 50 par page, cache Redis 60 s ; export CSV avec `format=csv` |
| GET | `/api/v1/logs/{id}` | tous | Détail d'un log |
| GET / POST | `/api/v1/files`, GET `/api/v1/files/{id}` | admin | Import CSV / JSON / TXT, validation, aperçu, statut d'indexation |
| GET | `/api/v1/stats/summary`, `/timeline`, `/breakdown` | tous | KPI, évolution, répartition, Top 10 des erreurs |
| GET | `/api/v1/stats/business?days=7\|30\|90\|365` | tous | Indicateurs commerciaux : conversion, panier moyen, abandon, paiements, entonnoir |
| GET | `/api/v1/stats/errors?days=1\|7\|30` | tous | Erreurs fréquentes et leur tendance (US07) |
| GET | `/api/v1/stats/abandonment?days=…` | tous | Analyse des abandons de panier (US12) |
| GET | `/api/v1/stats/anomalies` | admin | Détection des pics anormaux d'erreurs (module I) |
| GET · POST | `/api/v1/alerts`, `/alerts/check`, `/alerts/{id}/ack`, `/alerts/ack-all` | admin | Alertes déclenchées, vérification immédiate, acquittement |
| GET · POST · PATCH · DELETE | `/api/v1/alerts/rules`, `/alerts/rules/{id}`, `/alerts/rules/{id}/test` | admin | Règles d'alerte (seuil ou anomalie) |
| GET / POST / PATCH | `/api/v1/users` | admin | Comptes clients et catégories autorisées |
| GET | `/api/v1/search-history` | tous | Mes dernières recherches (MongoDB) |

Un client ne voit que les catégories de logs autorisées pour son compte.

### Interface web (Sprint 5)

| Page | Accès | Contenu |
|---|---|---|
| `/` | admin | Tableau de bord : 4 KPI, évolution 24 h / 7 j / 30 j, répartition par niveau, Top 5 des erreurs, derniers logs |
| `/` | client | Tableau de bord commercial : conversion, commandes, panier moyen, abandon, transactions par heure, moyens de paiement, entonnoir |
| `/logs` | tous | Recherche avec filtres, tri, pagination, détail d'un log, export CSV |
| `/historique` | tous | 20 dernières recherches, bouton « Relancer » |
| `/import` | admin | Glisser-déposer, barre de progression, aperçu, liste des fichiers et statut |
| `/utilisateurs` | admin | Création des clients, catégories autorisées, activation |

| `/alertes` | admin | Alertes déclenchées (acquittement) et règles d'alerte (création, test, activation) |
| `/anomalies` | admin | Courbe des erreurs, seuil d'anomalie, incidents détectés, lien vers les logs |
| `/erreurs` | admin | Erreurs les plus fréquentes, part, évolution, services touchés (US07) |
| `/abandons` | tous | Taux d'abandon, valeur perdue, produits, heures et pays (US12) |

Bootstrap 5, Bootstrap Icons et Chart.js sont inclus dans `webapp/app/static/vendor/` : l'interface fonctionne sans Internet.

Format TXT accepté (une ligne par log) : `2026-11-19T10:42:13Z ERROR [payment] Payment gateway timeout`.

### Recherche plein texte bilingue

La recherche (page Logs, `GET /api/v1/logs?q=…`) accepte le français et l'anglais : chaque mot est étendu à ses
synonymes avant d'interroger Elasticsearch (`webapp/app/services/text_search.py`). « paiement échoué » cherche donc
`(paiement | payment …) (échoué | failed | failure …)`. Accents, majuscules et pluriels sont ignorés, les petits mots
(« de », « la »…) aussi, et une faute de frappe est tolérée sur les mots de 5 lettres et plus. Les phrases entre
guillemets, les identifiants (ORD-100307) et les opérateurs (`|`, `-`, `*`) restent inchangés. La page Logs affiche
les extensions appliquées.

### Requêtes MongoDB (Outils → MongoDB)

Page d'administration pour interroger en lecture seule les collections `files` (avec les métadonnées des imports),
`users`, `search_history`, `alerts` et `alert_rules` : recherche simple (mots cherchés dans les champs principaux)
ou filtre MongoDB en syntaxe mongosh (`{ "metadata.error_rate": { $gt: 2 } }`, `ISODate(...)`), tri, limite,
projection et regroupement (`$group`). La commande mongosh équivalente est affichée. API : `POST /api/v1/mongo/query`.
Sécurité : administrateur uniquement, liste blanche de collections, `$where`/`$function` interdits, mots de passe jamais renvoyés.

### Streaming de l'indexation

Après un import (page Importation), un panneau « EN DIRECT » suit l'indexation par Logstash via le WebSocket
`/ws/files/<id>` : toutes les ~0,8 s le serveur interroge Elasticsearch (nombre de logs du fichier, niveaux,
histogramme par date) et pousse le résultat. Deux courbes se construisent en parallèle : la progression
(logs indexés et débit en logs/s) et le contenu du fichier (logs par date, erreurs en rouge).

### Alertes et détection d'anomalies (Sprint 6)

- **Worker** (`alert-worker`, fichier `webapp/worker.py`) : toutes les 60 s (`ALERT_CHECK_INTERVAL`), il évalue les règles actives,
  enregistre les alertes dans MongoDB (`alerts`) et notifie. Un délai de silence (*cooldown*) évite les doublons.
- **Règle « seuil »** : au moins N logs correspondant aux filtres (niveau, service, catégorie, type, mots) en X minutes.
- **Règle « anomalie »** : le dernier intervalle (5 min, 15 min ou 1 h) dépasse nettement la médiane des 24 intervalles
  précédents : `score = (valeur − médiane) / (1,4826 × MAD)` ≥ sensibilité (3,5 par défaut) et au moins N erreurs.
  La médiane et le MAD ne sont pas faussés par un pic passé, contrairement à la moyenne et à l'écart-type.
- **Notifications** : webhook Discord/Slack (`WEBHOOK_URL` ou par règle) et e-mail SMTP (`SMTP_HOST`…), tous facultatifs.
- **Temps réel (WebSocket)** : le worker publie chaque nouvelle alerte dans Redis (canal `lm:alerts`, pub/sub) ;
  l'application web la pousse immédiatement aux navigateurs connectés sur `/ws/alerts` (flask-sock, gunicorn `gthread`).
  Notification à l'écran, compteur du menu mis à jour, notification du navigateur si autorisée ; reconnexion automatique.
- 3 règles sont créées au premier démarrage. Démonstration en direct : `bash scripts/demo_alerte.sh` simule une panne de paiement.

### Kibana

`bash kibana/setup-kibana.sh` crée la vue de données « Logs e-commerce » et importe le dashboard exporté
(`kibana/dashboard-ecommerce.ndjson`). Construction du dashboard : voir `docs/kibana-dashboard.md`.

### Tests

```bash
docker compose exec webapp sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q"
```

Les tests utilisent des doubles de MongoDB (mongomock), Redis (fakeredis) et Elasticsearch : ils ne
modifient pas les données réelles.

## Arrêter

```bash
docker compose down        # arrête les conteneurs
docker compose down -v     # arrête et supprime aussi les données (volumes)
```

## Structure du dépôt

```
.
├── docker-compose.yml
├── .env.example
├── webapp/                 # Application Flask + worker d'alerting
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── worker.py
│   └── app/  (templates/, static/)
├── logstash/pipeline/      # Pipelines Logstash (test, puis CSV et JSON)
├── elasticsearch/          # Index template logs-ecommerce-*
├── kibana/                 # Exports des dashboards (NDJSON)
├── scripts/                # Générateur de logs e-commerce (Faker)
├── data/sample/            # Petits fichiers d'exemple
├── uploads/                # Dossier partagé webapp ↔ Logstash (non versionné)
├── tests/
└── docs/                   # Diagrammes, maquettes, modèle de données
```

## Gestion de projet

Backlog et sprints : Jira (projet SCRUM, 7 sprints d'une semaine).

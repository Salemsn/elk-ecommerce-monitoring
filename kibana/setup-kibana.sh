#!/usr/bin/env bash
# Prépare Kibana pour le projet (SCRUM-53) :
#  1. crée la vue de données « Logs e-commerce » (index logs-ecommerce-*, champ de temps @timestamp)
#  2. la définit comme vue par défaut
#  3. importe le dashboard exporté (kibana/dashboard-ecommerce.ndjson) s'il existe
# Usage (dans Ubuntu, depuis le dossier du projet) : bash kibana/setup-kibana.sh
set -e
KIBANA="${KIBANA_URL:-http://localhost:5601}"
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "Attente de Kibana sur $KIBANA ..."
until curl -s "$KIBANA/api/status" | grep -q '"level":"available"'; do sleep 5; printf "."; done
echo " prêt."

curl -s -X POST "$KIBANA/api/data_views/data_view" -H "kbn-xsrf: true" -H "Content-Type: application/json" -d '{
  "override": true,
  "data_view": {"id": "logs-ecommerce", "title": "logs-ecommerce-*", "name": "Logs e-commerce", "timeFieldName": "@timestamp"}
}' > /dev/null && echo "Vue de données « Logs e-commerce » créée."

curl -s -X POST "$KIBANA/api/data_views/default" -H "kbn-xsrf: true" -H "Content-Type: application/json" \
  -d '{"data_view_id": "logs-ecommerce", "force": true}' > /dev/null && echo "Définie comme vue par défaut."

if [ -f "$DIR/dashboard-ecommerce.ndjson" ]; then
  curl -s -X POST "$KIBANA/api/saved_objects/_import?overwrite=true" -H "kbn-xsrf: true" \
    -F "file=@$DIR/dashboard-ecommerce.ndjson" | grep -o '"successCount":[0-9]*' && echo "Dashboard importé."
else
  echo "Pas encore de dashboard exporté (kibana/dashboard-ecommerce.ndjson) : créez-le en suivant docs/kibana-dashboard.md."
fi
echo "Ouvrez $KIBANA/app/discover"

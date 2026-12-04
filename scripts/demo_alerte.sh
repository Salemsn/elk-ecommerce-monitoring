#!/usr/bin/env bash
# Démonstration du module d'alertes (Sprint 6) : simule une panne de paiement MAINTENANT.
# Écrit 25 erreurs « payment » horodatées à l'instant dans uploads/ ; Logstash les indexe,
# puis le worker déclenche « Pic d'erreurs de paiement » (≥ 10 erreurs en 5 min) en moins de 2 minutes.
# Usage (dans Ubuntu, depuis le dossier du projet) : bash scripts/demo_alerte.sh
set -e
cd "$(dirname "$0")/.."
FILE="uploads/demo_panne_paiement_$(date +%Y%m%d_%H%M%S).txt"
for i in $(seq 1 25); do
  TS=$(date -u -d "-$((25 - i)) seconds" +%Y-%m-%dT%H:%M:%SZ)
  if [ $((i % 5)) -eq 0 ]; then
    echo "$TS CRITICAL [payment] Bank API returned HTTP 502"
  else
    echo "$TS ERROR [payment] Payment gateway timeout after 30s"
  fi
done > "$FILE"
echo "Panne simulée : $FILE (25 erreurs de paiement)."
echo "Dans 1 à 2 minutes : page Alertes → « Pic d'erreurs de paiement » (ou cliquez sur « Vérifier maintenant »)."

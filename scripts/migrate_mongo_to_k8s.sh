#!/usr/bin/env bash
set -e

NAMESPACE="poc-scraper"
POD_NAME="mongodb-scraper-0"
LOCAL_PORT=27020

echo "[*] Verificando que el pod de MongoDB en K8s esté listo..."
kubectl wait --for=condition=ready pod/"$POD_NAME" -n "$NAMESPACE" --timeout=120s

echo "[*] Abriendo túnel temporal port-forward hacia $POD_NAME en puerto $LOCAL_PORT..."
kubectl port-forward pod/"$POD_NAME" -n "$NAMESPACE" $LOCAL_PORT:27017 > /dev/null 2>&1 &
PF_PID=$!

trap "echo '[*] Cerrando port-forward (PID: $PF_PID)...'; kill $PF_PID 2>/dev/null || true" EXIT

sleep 2

PYTHON_BIN="/home/savaged22/tools/tools_env/bin/python"
if [ ! -f "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

echo "[*] Iniciando copia de colecciones desde Docker (27019) a K8s ($LOCAL_PORT)..."
"$PYTHON_BIN" "$(dirname "$0")/migrate_to_k8s.py" \
  --source "mongodb://localhost:27019/scraper_db" \
  --target "mongodb://scraper_admin:scraper_secure_pass_2026@127.0.0.1:$LOCAL_PORT/scraper_db?authSource=admin"

echo "[✓] Proceso de migración finalizado exitosamente."


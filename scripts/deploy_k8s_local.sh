#!/usr/bin/env bash
set -e

NAMESPACE="poc-scraper"
REPO="ghcr.io/savaged-22/poc-scraper"
TAG="local-$(date +%s)"

echo "[*] 1. Creando namespace '$NAMESPACE'..."
kubectl apply -f k8s/namespace.yaml

echo "[*] 2. Aplicando Secrets..."
kubectl apply -f k8s/mongodb-secret.yaml
kubectl apply -f k8s/backend-secret.yaml

echo "[*] 3. Aplicando MongoDB StatefulSet & Service..."
kubectl apply -f k8s/mongodb-service.yaml
kubectl apply -f k8s/mongodb-statefulset.yaml

echo "[*] 4. Esperando a que MongoDB esté operativo..."
kubectl rollout status statefulset/mongodb-scraper -n "$NAMESPACE" --timeout=180s

echo "[*] 5. Compilando imagen Docker localmente: $REPO:$TAG..."
docker build -t "$REPO:$TAG" -t "$REPO:latest" .

echo "[*] 6. Importando imagen a containerd de k3s..."
docker save "$REPO:$TAG" | sudo k3s ctr images import -

echo "[*] 7. Desplegando Backend y Tailscale Ingress..."
kubectl apply -f k8s/backend-service.yaml
kubectl apply -f k8s/backend-deployment.yaml
kubectl apply -f k8s/backend-ingress.yaml

kubectl set image deployment/poc-scraper-backend poc-scraper-api="$REPO:$TAG" -n "$NAMESPACE"

echo "[*] 8. Esperando rollout del Backend..."
kubectl rollout status deployment/poc-scraper-backend -n "$NAMESPACE" --timeout=180s

echo "[*] 9. Estado de recursos en '$NAMESPACE':"
kubectl get pods,svc,ingress -n "$NAMESPACE"


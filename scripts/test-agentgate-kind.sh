#!/usr/bin/env bash
# Creates and removes only its own kind cluster. Requires a freshly built agentgate-local:2.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
cluster="agcheck-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
cleanup_agentgate_cluster() {
  kind delete cluster --name "$cluster"
  rm -f "$KUBECONFIG"
  rmdir "$work"
}
trap cleanup_agentgate_cluster EXIT
kind create cluster --name "$cluster" --image kindest/node:v1.37.0 --wait 120s
platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
docker pull postgres:17-alpine
docker pull quay.io/keycloak/keycloak:26.4.7
# Load only the native manifest on Docker installations using the containerd image store.
docker save --platform "$platform" postgres:17-alpine quay.io/keycloak/keycloak:26.4.7 agentgate-local:2 |
  docker exec -i "$cluster-control-plane" ctr -n k8s.io images import --platform "$platform" - >/dev/null
python3 -u evals/agentgate/cluster.py

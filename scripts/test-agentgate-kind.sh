#!/usr/bin/env bash
# Creates and removes only its own kind cluster. Requires a freshly built agentgate-local:2.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
cluster="agcheck-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
cleanup_agentgate_cluster() {
  kind delete cluster --name "$cluster"
  rm -f "$KUBECONFIG" "$work/gate.tar" "$work/services.tar"
  rmdir "$work"
}
trap cleanup_agentgate_cluster EXIT
kind create cluster --name "$cluster" --image kindest/node:v1.37.0 --wait 120s --config - <<'YAML'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
  - role: worker
  - role: worker
YAML
platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
docker pull postgres:17-alpine
docker pull quay.io/keycloak/keycloak:26.4.7
# Import only native manifests, even with a containerd-backed Docker installation.
docker save --platform "$platform" -o "$work/gate.tar" agentgate-local:2
docker save --platform "$platform" -o "$work/services.tar" postgres:17-alpine quay.io/keycloak/keycloak:26.4.7
import_agentgate_image() {
  docker exec -i "$1" ctr -n k8s.io images import --platform "$platform" - < "$2" >/dev/null
}
import_agentgate_image "$cluster-control-plane" "$work/services.tar"
for node in "$cluster-control-plane" "$cluster-worker" "$cluster-worker2"; do
  import_agentgate_image "$node" "$work/gate.tar"
done
kubectl label node "$cluster-worker" topology.kubernetes.io/zone=trial-a
kubectl label node "$cluster-worker2" topology.kubernetes.io/zone=trial-b
kubectl wait --for=condition=Ready nodes --all --timeout=90s
python3 -u evals/agentgate/cluster.py

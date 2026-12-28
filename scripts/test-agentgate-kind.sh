#!/usr/bin/env bash
# Creates and removes only its own kind cluster. Requires a freshly built agentgate-local:2.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
export KUBECONFIG="$work/kubeconfig"
cluster="agcheck-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
export AGENTGATE_KIND_NAME="$cluster"
cleanup_agentgate_cluster() {
  if [[ "$?" != 0 ]]; then
    kubectl get pods -A -o wide || true
    kubectl get events --field-selector type=Warning | tail -15 || true
  fi
  kind delete cluster --name "$cluster"
  rm -f "$KUBECONFIG" "$work/gate.tar" "$work/services.tar" "$work/operator.yaml" "$work/ha.tar"
  rmdir "$work"
}
trap cleanup_agentgate_cluster EXIT
extra=""
if [[ "${AGENTGATE_HA:-0}" == 1 ]]; then extra="  - role: worker"; fi
kind create cluster --name "$cluster" --image kindest/node:v1.37.0 --wait 120s --config - <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
  - role: worker
  - role: worker
$extra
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
if [[ "${AGENTGATE_HA:-0}" == 1 ]]; then
  kubectl label node "$cluster-worker3" topology.kubernetes.io/zone=trial-c
  import_agentgate_image "$cluster-worker3" "$work/gate.tar"
  operator=ghcr.io/cloudnative-pg/cloudnative-pg:1.31.0
  postgres=$(awk '/imageName:/ {print $2}' ops/agentgate/ha/cluster.yaml)
  curl -fsSL --retry 3 -o "$work/operator.yaml" https://github.com/cloudnative-pg/cloudnative-pg/releases/download/v1.31.0/cnpg-1.31.0.yaml
  echo "8c21ba315125dc9b32f7c7e91dd25afd417b13865d5d4b1fd924b3387a404520  $work/operator.yaml" | shasum -a 256 -c -
  docker pull "$operator@sha256:6ed63fb1eabc68487e1abdc5ca70973ccb8caced885f887a8953f0260ca9293e"
  docker tag "$operator@sha256:6ed63fb1eabc68487e1abdc5ca70973ccb8caced885f887a8953f0260ca9293e" "$operator"
  docker pull "$postgres"
  docker tag "$postgres" "${postgres%@*}"
  docker save --platform "$platform" -o "$work/ha.tar" "$operator" "${postgres%@*}"
  for node in "$cluster-worker" "$cluster-worker2" "$cluster-worker3" "$cluster-control-plane"; do
    import_agentgate_image "$node" "$work/ha.tar"
  done
  # Keep the operator outside the simulated failure on the worker running the primary.
  sed 's/imagePullPolicy: Always/imagePullPolicy: IfNotPresent/' "$work/operator.yaml" | kubectl apply --server-side -f - >/dev/null
  kubectl -n cnpg-system patch deployment cnpg-controller-manager --type merge -p "{\"spec\":{\"template\":{\"spec\":{\"nodeName\":\"$cluster-control-plane\"}}}}"
  kubectl -n cnpg-system rollout status deployment/cnpg-controller-manager --timeout=120s
  kubectl apply -f ops/agentgate/ha/cluster.yaml
fi
kubectl wait --for=condition=Ready nodes --all --timeout=90s
python3 -u evals/agentgate/cluster.py

#!/usr/bin/env bash
# CI only. Run in a disposable checkout with an empty sandbox.
set -euo pipefail
cd "$(dirname "$0")/.."
export AGENTGATE_HOME="$(./agentgate home)"
if [[ -e "$AGENTGATE_HOME" ]]; then
  echo "Refusing to remove an existing workspace" >&2
  exit 1
fi
sandbox_compose() {
  docker compose -p "$(basename "$AGENTGATE_HOME")" -f compose.agentgate.yml "$@"
}
trap './agentgate down --remove-sandbox-data' EXIT
./agentgate up
./agentgate doctor
./agentgate verify
node apps/web/tests/agentgate-v2.cjs "$AGENTGATE_HOME"
sandbox_compose exec -T db createdb -U agentgate restored
sandbox_compose exec -T db pg_dump -U agentgate -Fc agentgate |
  sandbox_compose exec -T db pg_restore --exit-on-error -U agentgate -d restored
test "$(sandbox_compose exec -T db psql -U agentgate -d restored -Atc "SELECT count(*) FROM ag_requests WHERE status='simulated'")" = 2
./agentgate prune
sandbox_compose stop db
test "$(curl --silent -o /dev/null -w '%{http_code}' http://127.0.0.1:9187/readyz)" = 503

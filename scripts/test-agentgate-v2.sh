#!/usr/bin/env bash
# CI only. Run in a disposable checkout with an empty sandbox.
set -euo pipefail
cd "$(dirname "$0")/.."
export AGENTGATE_TEST_RUN="$(python3 -c 'import secrets;print(secrets.token_hex(10))')"
export AGENTGATE_HOME="$(./agentgate home)"
if [[ -e "$AGENTGATE_HOME" ]]; then
  echo "Refusing to remove an existing workspace" >&2
  exit 1
fi
sandbox_compose() {
  docker compose -p "$(basename "$AGENTGATE_HOME")" -f compose.agentgate.yml "$@"
}
teardown_test_stack() {
  ./agentgate down --remove-sandbox-data
  if [[ "$AGENTGATE_HOME" == "$HOME/.local/share/agentgate-"*-"$AGENTGATE_TEST_RUN" ]]; then
    rm -rf -- "$AGENTGATE_HOME"
  fi
}
trap teardown_test_stack EXIT
./agentgate init
python3 evals/agentgate/reviewer_mfa.py
./agentgate up
./agentgate doctor
./agentgate verify
sandbox_compose exec -T gateway python - < evals/agentgate/postgres.py
node apps/web/tests/agentgate-v2.cjs "$AGENTGATE_HOME"
sandbox_compose exec -T db createdb -U agentgate restored
sandbox_compose exec -T db pg_dump -U agentgate -Fc agentgate |
  sandbox_compose exec -T db pg_restore --exit-on-error -U agentgate -d restored
test "$(sandbox_compose exec -T db psql -U agentgate -d restored -Atc "SELECT count(*) FROM ag_requests WHERE status='simulated'")" = 2
./agentgate prune
sandbox_compose stop db
test "$(curl --silent -o /dev/null -w '%{http_code}' http://127.0.0.1:9187/readyz)" = 503

python3 - <<'PYTHON'
import runpy
from urllib.error import HTTPError

sandbox=runpy.run_path("agentgate")
access=sandbox["token"]("triage")
rpc=sandbox["rpc"]
try:
    rpc(access,"tools/list")
except HTTPError as e:
    assert e.code==503 and e.read()==b'{"error":"service_unavailable"}'
else:
    raise AssertionError("Discovery succeeded without storage")
result=rpc(access,"tools/call",name="k8s_workload_health",arguments={"source":"kubernetes"})
assert result["isError"] and result["content"][0]["text"]=="service_unavailable"
print("Discovery and invocation failed closed during database outage")
PYTHON

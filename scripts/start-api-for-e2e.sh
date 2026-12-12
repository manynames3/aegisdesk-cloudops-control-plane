#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="$ROOT_DIR/services/api"
PYTHON_BIN="${AEGISDESK_API_PYTHON:-python}"

if [[ -x "$API_DIR/.venv/bin/python" && -z "${AEGISDESK_API_PYTHON:-}" ]]; then
  PYTHON_BIN="$API_DIR/.venv/bin/python"
fi

cd "$API_DIR"

export AEGISDESK_DB_PATH=:memory: AEGISDESK_STORE_BACKEND=sqlite
export AEGISDESK_AUTH_MODE=hmac AEGISDESK_PERSONA_ISSUER_ENABLED=true
export AEGISDESK_DATA_BOUNDARY_MODE=evaluation AEGISDESK_POLICY_MODE=python
export AEGISDESK_ENABLE_BEDROCK=false AEGISDESK_ENABLE_COST_EXPLORER=false
export AEGISDESK_INCIDENT_CONTEXT_ADAPTER=local_fixture
export AEGISDESK_TICKET_ADAPTER=jira AEGISDESK_JIRA_BASE_URL=http://127.0.0.1:8766
export AEGISDESK_JIRA_EMAIL=e2e@example.test AEGISDESK_JIRA_API_TOKEN=controlled-test-credential AEGISDESK_JIRA_PROJECT_KEY=OPS
unset OTEL_EXPORTER_OTLP_ENDPOINT

exec "$PYTHON_BIN" -m uvicorn app.main:app --host 127.0.0.1 --port "${AEGISDESK_API_PORT:-8000}"

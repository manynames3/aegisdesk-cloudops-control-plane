#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Keep the standalone image independent of AWS, Lambda and the test runner.
inputs=$(mktemp)
trap 'rm -f "$inputs"' EXIT
grep -Ev '^(boto3|mangum|pytest)' services/api/requirements.txt > "$inputs"
uv pip compile "$inputs" services/mcp-tools/{requirements,agentgate-requirements}.txt \
  --python-version 3.12 --python-platform linux --generate-hashes --only-binary :all: \
  --no-annotate --no-header --quiet -o services/mcp-tools/agentgate.lock

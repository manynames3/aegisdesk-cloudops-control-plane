#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Keep the demo out of both the Lambda dependency tree and the stdio environment.
base="$PWD/services/mcp-tools/.venv/gateway"
mkdir -p "$(dirname "$base")"
python_bin="${AGENTGATE_PYTHON:-python3.12}"
if ! command -v "$python_bin" >/dev/null; then
  echo "Python 3.12 is required. Set AGENTGATE_PYTHON to its executable." >&2
  exit 1
fi
"$python_bin" -I scripts/agentgate-bootstrap.py "$base"
py="$base/bin/python"

case "$(uname -sm)" in
  'Darwin arm64') arch=darwin_arm64_static; sha=25bb390076004088c21f5f8ecf99ff75f3d7510a208217301d8d009bc7d384f1 ;;
  'Darwin x86_64') arch=darwin_amd64; sha=dd9596c39197c7aed6d828c96e44dab7014897f0dc50de1cb2f9c62a7fb8198d ;;
  'Linux x86_64') arch=linux_amd64_static; sha=eb9f15fa31dcef64b0becae753dbd3e27ec6fe7641748614d4ea7903af50bd1c ;;
  'Linux aarch64') arch=linux_arm64_static; sha=74ebcc877967025eefbf609436ae620470ddb6a504547d577b717c5610fc85c5 ;;
  *) echo "Unsupported local OPA platform" >&2; exit 1 ;;
esac
opa="$base/opa-1.23.3"
if [[ ! -f "$opa" ]]; then
  curl --fail --silent --show-error --location --retry 2 "https://openpolicyagent.org/downloads/v1.23.3/opa_$arch" -o "$opa.download"
  mv "$opa.download" "$opa"
fi
"$py" -c 'import sys,hashlib;sys.exit(0 if hashlib.file_digest(open(sys.argv[1],"rb"),"sha256").hexdigest()==sys.argv[2] else "OPA checksum mismatch")' "$opa" "$sha"
chmod +x "$opa"
mode="${1:-demo}"
if [[ "$mode" == demo && ! -x apps/web/node_modules/.bin/next ]]; then
  npm ci --prefix apps/web
fi
export PYTHONPATH="$PWD/services/api:$PWD/services/mcp-tools"
export AEGISDESK_OPA_EXECUTABLE="$opa" AEGISDESK_OPA_POLICY_PATH="$PWD/policies"
export AEGISDESK_POLICY_MODE=opa_subprocess AEGISDESK_OPA_TIMEOUT_SECONDS=0.5
case "$mode" in
  demo)
    exec env -i HOME="$HOME" PATH="$PATH" PYTHONPATH="$PYTHONPATH" \
      AEGISDESK_OPA_EXECUTABLE="$opa" AEGISDESK_OPA_POLICY_PATH="$PWD/policies" \
      AEGISDESK_POLICY_MODE=opa_subprocess AEGISDESK_OPA_TIMEOUT_SECONDS=0.5 \
      AWS_EC2_METADATA_DISABLED=true "$py" scripts/agentgate_demo.py ;;
  smoke) exec "$py" -m pytest -q services/mcp-tools/tests -k 'test_incident or test_simulation_http or test_audit_scope or test_terraform' ;;
  evals) "$opa" test policies; exec "$py" evals/agentgate/run.py ;;
  *) exit 2 ;;
esac

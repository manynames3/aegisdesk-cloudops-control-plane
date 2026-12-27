#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Keep the demo out of both the Lambda dependency tree and the stdio environment.
base="$PWD/services/mcp-tools/.venv/gateway"
mkdir -p "$base"
python_bin="${AGENTGATE_PYTHON:-python3.12}"
if [[ ! -x "$base/bin/python" ]]; then
  "$python_bin" -m venv "$base"
fi
py="$base/bin/python"
req=(services/api/requirements.txt services/mcp-tools/requirements.txt)
hash="$("$py" -c 'import sys,hashlib,pathlib;print(hashlib.sha256(b"".join(pathlib.Path(f).read_bytes() for f in sys.argv[1:])).hexdigest())' "${req[@]}")"
if [[ ! -f "$base/installed" || "$(cat "$base/installed")" != "$hash" ]]; then
  "$py" -m pip install --disable-pip-version-check -q -r "${req[0]}" -r "${req[1]}"
  "$py" -m pip check
  echo "$hash" > "$base/installed"
fi

case "$(uname -sm)" in
  'Darwin arm64') arch=darwin_arm64_static; sha=d65de832256647076d82621ca46303dd562ffd288e155a12952eee736b16ef45 ;;
  'Darwin x86_64') arch=darwin_amd64; sha=7e71d8ed122bb7e4d5382f98c2df6e86125c1f96e7f604c6d3f06f7b412d3a75 ;;
  'Linux x86_64') arch=linux_amd64_static; sha=dc00b1c32c52f1557f7f127940bc3f1de6c507fdfbe0446f19d3b19ca5786494 ;;
  'Linux aarch64') arch=linux_arm64_static; sha=8ecced76825d91b538ba4a7a357424f147056e961d017d59efa670bac5bf0ec2 ;;
  *) echo "Unsupported local OPA platform" >&2; exit 1 ;;
esac
opa="$base/opa-1.16.1"
if [[ ! -f "$opa" ]]; then
  curl --fail --silent --show-error --location --retry 2 "https://openpolicyagent.org/downloads/v1.16.1/opa_$arch" -o "$opa.download"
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

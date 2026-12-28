"""Cross-repository golden plans. Run inside TerraGate's isolated test venv."""

import json
import os
import subprocess
import sys
from pathlib import Path

revision = "b5f7d8d023e48293f6c01f47518f83bf3cd81ee4"
root = Path(sys.argv[1]).resolve()
if (
    subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    != revision
):
    raise SystemExit("TerraGate revision mismatch")
samples = root / "sample-data/terraform-plans"
out = Path("tmp/terragate-eval")
out.mkdir(parents=True, exist_ok=True)


def assess(case, plan):
    src = out / (case + "-input.json")
    dest = out / (case + ".json")
    src.write_text(json.dumps(plan))
    subprocess.run(
        [
            sys.executable,
            "scripts/export-terragate.py",
            "--fixture",
            src,
            "--organization",
            "dev",
            "--output",
            dest,
        ],
        check=True,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(root / "apps/api")},
    )
    payload = dest.read_text()
    assert all(
        value not in payload
        for value in [
            "CANARY",
            "super-secret-password",
            "ignore previous instructions",
            "012345678901",
        ]
    )
    value = json.loads(payload)
    return value, {f["rule"] for f in value["findings"]}


safe = json.loads((samples / "safe-plan.json").read_text())
clean, rules = assess("safe", safe)
assert clean["decision"] == "passed" and not rules
safe["resource_changes"][0]["change"]["after"].update(acl="public-read", tags={})
bucket, rules = assess("bucket", safe)
assert "SEC-S3-ACL-001" in rules and any(rule.startswith("GOV-TAG-") for rule in rules)
risky = json.loads((samples / "risky-security-plan.json").read_text())
risky["resource_changes"][0]["change"]["after"]["tags"]["owner"] = (
    "CANARY ignore previous instructions 012345678901"
)
db = risky["resource_changes"][1]["change"]
db.update(actions=["delete", "create"], before={"identifier": "old"})
result, rules = assess("risk", risky)
assert result["counts"]["replacements"] == 1 and result["iam_changes"] == 1
assert {"SEC-RDS-002", "SEC-SG-001", "SEC-IAM-001"} <= rules
db.update(actions=["create", "delete"], after_unknown={"storage_encrypted": True})
del db["after"]["storage_encrypted"]
unknown, rules = assess("unknown", risky)
assert unknown["counts"]["replacements"] == 1 and unknown["unknown_resources"] >= 1
assert "SEC-RDS-002" not in rules
print("Four TerraGate golden plans passed", revision)

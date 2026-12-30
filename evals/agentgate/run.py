"""Emit only case names and outcomes. Raw captures never leave the test runner."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest


def checksum(paths):
    return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(paths))).hexdigest()


out = Path("tmp/agentgate-results")
out.mkdir(parents=True, exist_ok=True)
xml = out / "local.xml"
result = pytest.main(
    ["services/mcp-tools/tests", "-q", "--tb=short", "--junitxml", str(xml)]
)
cases = {}
for test in ElementTree.parse(xml).iter("testcase"):
    cases[test.attrib["name"]] = next(
        (s for s in ["failure", "error", "skipped"] if test.find(s) is not None), "pass"
    )
counts = {s: list(cases.values()).count(s) for s in set(cases.values())}
report = {
    "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "policy_sha256": checksum(Path("policies").glob("*.rego")),
    "fixture_sha256": checksum([Path("evals/agentgate/review.json")]),
    "source": "TerraGate integration"
    if os.getenv("AGENTGATE_INTEGRATION")
    else "offline fixture",
    "integration_sha256": checksum([Path(os.environ["AGENTGATE_INTEGRATION"])])
    if os.getenv("AGENTGATE_INTEGRATION")
    else None,
    "counts": counts,
    "cases": cases,
}
(out / "results.json").write_text(json.dumps(report, indent=2) + "\n")
lines = [
    "## AgentGate controls",
    "",
    report["source"] + " · " + report["commit"],
    "",
    "| Case | Result |",
    "|---|---|",
]
lines.extend(f"| `{name}` | {status} |" for name, status in cases.items())
summary = "\n".join(lines) + "\n"
(out / "summary.md").write_text(summary)
if os.getenv("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(summary)
raise SystemExit(int(result) or int(set(counts) != {"pass"}))

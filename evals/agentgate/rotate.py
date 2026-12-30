"""Operate only on the freshly generated sandbox. Never log bearer material."""

import json
import os
import runpy
import secrets
import time
from urllib.error import HTTPError

launcher = runpy.run_path("agentgate")
home = launcher["home"]
if not os.environ.get("AGENTGATE_TEST_RUN") or not home.name.endswith(
    "-" + os.environ["AGENTGATE_TEST_RUN"]
):
    raise SystemExit("Disposable sandbox required")
settings = json.loads((home / "config.json").read_text())
assert settings["profile"] == "sandbox"
subject = next(
    g["subject"] for g in settings["identity"]["grants"] if g["scope"] == "triage"
)
compose = launcher["compose"]
token = launcher["token"]
rpc = launcher["rpc"]


def change(action):
    compose(
        "exec",
        "-T",
        "gateway",
        "python",
        "-m",
        "app.agentgate.ops",
        action,
        "--team",
        "payments",
        "--subject",
        subject,
    )


def denied(value):
    try:
        rpc(value, "tools/list")
    except HTTPError as exc:
        assert exc.code == 401
    else:
        raise AssertionError("Stale access accepted")


old = token("triage")
assert rpc(old, "tools/list")["tools"]
change("suspend")
denied(old)
denied(token("triage"))
change("resume")
denied(old)
time.sleep(1.1)
assert rpc(token("triage"), "tools/list")["tools"]
print(
    "Revocation across active sessions and fresh-token-only resumption passed",
    flush=True,
)

# Replace the fictional client and issuer keys using only the disposable realm import.
realm = json.loads((home / "realm.json").read_text())
replacement = secrets.token_urlsafe(32)
next(c for c in realm["clients"] if c["clientId"] == "ag-triage")["secret"] = (
    replacement
)
(home / "realm.json").write_text(json.dumps(realm))
compose("stop", "keycloak")
compose("stop", "gateway")
launcher["start_stack"]()
try:
    token("triage")
except HTTPError as exc:
    assert exc.code in {400, 401}
else:
    raise AssertionError("Retired client secret accepted")
(home / "triage").write_text(replacement)
assert rpc(token("triage"), "tools/list")["tools"]
print("Rotated client secret accepted and old secret rejected")

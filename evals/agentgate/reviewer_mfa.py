"""Configure a real password and OTP ceremony in the disposable Keycloak realm only."""

import json
import os
import secrets
from pathlib import Path


def execution(provider, priority, config=None):
    entry = {"authenticator": provider, "priority": priority, "requirement": "REQUIRED"}
    if config:
        entry["authenticatorConfig"] = config
    return entry


def flow(alias, top_level, steps):
    return {
        "alias": alias,
        "providerId": "basic-flow",
        "topLevel": top_level,
        "builtIn": False,
        "authenticationExecutions": steps,
    }


def prepare():
    home = Path(os.environ["AGENTGATE_HOME"])
    suffix = os.environ["AGENTGATE_TEST_RUN"]
    if not suffix or not home.name.endswith("-" + suffix):
        raise SystemExit("Only supported for a disposable integration run")
    config = json.loads((home / "config.json").read_text())
    if config["profile"] != "sandbox":
        raise SystemExit("Refusing to modify a shared identity provider")
    realm = json.loads((home / "realm.json").read_text())
    user = next(u for u in realm["users"] if u["username"] == "reviewer")
    seed = secrets.token_hex(20)
    user["credentials"].append(
        {
            "type": "otp",
            "userLabel": "Disposable reviewer authenticator",
            "secretData": json.dumps({"value": seed}),
            "credentialData": json.dumps(
                {
                    "subType": "totp",
                    "digits": 6,
                    "counter": 0,
                    "period": 30,
                    "algorithm": "HmacSHA1",
                }
            ),
        }
    )
    ui = next(c for c in realm["clients"] if c["clientId"] == "review-ui")
    ui["defaultClientScopes"].append("acr")
    realm["browserFlow"] = "review-browser"
    realm["authenticatorConfig"] = [
        {
            "alias": "two-factors",
            "config": {"loa-condition-level": "2", "loa-max-age": "0"},
        }
    ]
    realm["authenticationFlows"] = [
        flow(
            "review-browser",
            True,
            [
                execution("auth-username-password-form", 10),
                {
                    "flowAlias": "review-step-up",
                    "authenticatorFlow": True,
                    "priority": 20,
                    "requirement": "CONDITIONAL",
                },
            ],
        ),
        flow(
            "review-step-up",
            False,
            [
                execution("conditional-level-of-authentication", 10, "two-factors"),
                execution("auth-otp-form", 20),
            ],
        ),
    ]
    config["identity"]["reviewer_acr"] = "2"
    (home / "realm.json").write_text(json.dumps(realm))
    (home / "config.json").write_text(json.dumps(config))
    with (home / "test-otp").open("x") as f:
        f.write(seed)


if __name__ == "__main__":
    os.umask(0o077)
    prepare()

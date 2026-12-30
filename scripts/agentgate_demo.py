"""Short-lived local credentials and a disposable fictional review workspace."""

import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from app.agentgate.core import Gateway, authenticate, digest
from app.agentgate.dispatch import dispatch
from app.agentgate.snapshots import ingest
from app.auth import create_persona_token
from app.models import Actor
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def seed(root):
    server = root / "server"
    agents = root / "agents"
    agents.mkdir(mode=0o700)
    server.mkdir(mode=0o700)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    os.environ.update(
        AEGISDESK_DB_PATH=str(server / "demo.db"),
        AGENTGATE_REGISTRY=str(server / "registry.json"),
        AEGISDESK_AUTH_MODE="jwks",
        AEGISDESK_JWT_AUDIENCE="local-review-api",
        AEGISDESK_PERSONA_ISSUER_ENABLED="false",
        AEGISDESK_PERSONA_AUTH_ENABLED="false",
        AEGISDESK_JWKS_PUBLIC_KEY_PEM=private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode(),
        AEGISDESK_JWKS_PRIVATE_KEY_PEM=private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )
    token = create_persona_token(
        Actor(user_id="local-reviewer", role="manager", team="payments")
    )
    del os.environ["AEGISDESK_JWKS_PRIVATE_KEY_PEM"]
    (root / "reviewer.token").write_text(token)
    now = int(time.time())
    metrics_token = secrets.token_urlsafe(40)
    (root / "metrics.token").write_text(metrics_token)
    os.environ["AGENTGATE_METRICS_DIGEST"] = digest(metrics_token)
    grants = {}
    for name in ("triage", "release", "audit", "other"):
        token = secrets.token_urlsafe(40)
        (agents / (name + ".token")).write_text(token)
        grants[digest(token)] = {
            "subject": name + "-user",
            "team": "platform" if name == "other" else "payments",
            "client": "local-" + name,
            "scope": "triage" if name == "other" else name,
            "environments": ["dev"],
            "role": "manager" if name == "audit" else "employee",
            "expires": now + 3600,
        }
    (server / "registry.json").write_text(json.dumps(grants))
    gw = Gateway()
    fixture = json.loads(Path("evals/agentgate/review.json").read_text())
    fixture["completed_at"] = now - 60
    data = json.dumps(fixture)
    ingest(gw, data, digest(data), {"fictional": "payments"})
    for team in ("payments", "platform"):
        stamp = datetime.now(UTC).isoformat()
        gw.store.save_case(
            {
                "team": team,
                "incident_id": "INC-" + team.upper(),
                "owner": "demo-user",
                "title": "Checkout timeout",
                "status": "open",
                "severity": "high",
                "environment": "dev",
                "version": 1,
                "description": "Fictional case for local review",
                "service": "checkout",
                "resource": "demo",
                "evidence": None,
                "evidence_state": "unavailable",
                "evidence_checked_at": stamp,
                "evidence_error": "Offline demo",
                "evidence_filter": "",
                "created_at": stamp,
                "updated_at": stamp,
                "notes": [],
                "actions": [],
                "external_ticket": None,
                "runbooks": [],
                "timeline": [],
            },
            0,
        )
    release = authenticate((agents / "release.token").read_text())
    dispatch(
        gw,
        release,
        "approval_request_create",
        {"review_id": "review_demo", "expected_revision": 1, "idempotency_key": "demo"},
    )
    gw.store._conn.close()


def main():
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="agentgate-") as folder:
        seed(Path(folder))
        print(
            f"Local reviewer and agent credential files (one hour): {folder}",
            flush=True,
        )
        print(
            "Review UI http://127.0.0.1:3187 · MCP http://127.0.0.1:9187/mcp",
            flush=True,
        )
        servers = []
        try:
            for cmd, env in [
                ([sys.executable, "services/mcp-tools/agentgate.py"], {}),
                (
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "app.main:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "8187",
                        "--no-access-log",
                    ],
                    {
                        "AGENTGATE_REVIEW_ENABLED": "1",
                        "AGENTGATE_REVIEW_GRANTS": json.dumps(
                            {"payments": {"local-reviewer": ["dev"]}}
                        ),
                        "AEGISDESK_CORS_ORIGINS": "http://127.0.0.1:3187",
                    },
                ),
                (
                    [
                        "npm",
                        "--prefix",
                        "apps/web",
                        "run",
                        "dev",
                        "--",
                        "--hostname",
                        "127.0.0.1",
                        "--port",
                        "3187",
                    ],
                    {
                        "NEXT_PUBLIC_AGENTGATE": "local",
                        "NEXT_PUBLIC_API_BASE_URL": "http://127.0.0.1:8187",
                        "NEXT_PUBLIC_SHOW_EVALUATION_TOOLS": "false",
                        "NEXT_TELEMETRY_DISABLED": "1",
                    },
                ),
            ]:
                servers.append(
                    subprocess.Popen(
                        cmd,
                        env={
                            **(
                                {k: os.environ[k] for k in ("PATH", "HOME")}
                                if cmd[0] == "npm"
                                else os.environ
                            ),
                            **env,
                        },
                        start_new_session=True,
                    )
                )
            while all(p.poll() is None for p in servers):
                time.sleep(0.25)
            raise SystemExit("A demo process stopped. Check ports 3187, 8187 and 9187.")
        except KeyboardInterrupt:
            pass
        finally:
            # npm can relay a second SIGINT while children are stopping.
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            for p in servers:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGTERM)
            for p in servers:
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    main()

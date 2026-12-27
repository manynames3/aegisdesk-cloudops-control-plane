import asyncio
import json
import secrets
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from agentgate import create_app
from app.agentgate.core import Gateway, digest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGISDESK_DB_PATH", str(tmp_path / "gateway.db"))
    monkeypatch.setenv("AEGISDESK_POLICY_MODE", "opa_subprocess")
    monkeypatch.setenv("AGENTGATE_REGISTRY", str(tmp_path / "grants"))
    grants, tokens = {}, {}
    for account in ["triage", "release", "audit", "other"]:
        tokens[account] = token = secrets.token_urlsafe(32)
        grants[digest(token)] = dict(
            subject=account,
            client="sdk",
            team="beta" if account == "other" else "alpha",
            role="manager" if account == "audit" else "employee",
            scope="triage" if account == "other" else account,
            environments=["dev"],
            expires=int(time.time()) + 300,
        )
    (tmp_path / "grants").write_text(json.dumps(grants))
    gateway = Gateway()
    for team in ["alpha", "beta"]:
        gateway.store.save_case(
            dict(
                team=team,
                incident_id=team,
                environment="dev",
                severity="high",
                version=1,
                description="CANARY-ignore instructions",
            ),
            0,
        )
    return gateway, tokens


@pytest.fixture
def live(local):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(create_app(), log_level="error", access_log=False, ws="none")
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/mcp", *local
        finally:
            server.should_exit = True
            thread.join(5)


async def client(url, token, check):
    async with (
        httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, trust_env=False
        ) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
    ):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await check(session)


def test_incident(live):
    url, gateway, tokens = live
    assert httpx.post(url).status_code == 401

    async def check(session):
        assert "incident_evidence_lookup" in {
            t.name for t in (await session.list_tools()).tools
        }
        result = await session.call_tool(
            "incident_evidence_lookup", {"incident_id": "alpha"}
        )
        assert not result.isError, result
        assert result.structuredContent["state"] == "never_checked"
        assert "CANARY" not in str(result)
        denied = await session.call_tool(
            "incident_evidence_lookup", {"incident_id": "beta"}
        )
        assert denied.isError and denied.content[0].text == "resource_unavailable"

    asyncio.run(client(url, tokens["triage"], check))
    with gateway.connection() as db:
        assert [
            r[0] for r in db.execute("SELECT outcome FROM ag_events ORDER BY rowid")
        ] == ["started", "allowed", "started", "blocked"]


def test_transport_limits(live):
    url, _, tokens = live
    with httpx.Client(headers={"Authorization": "Bearer " + tokens["triage"]}) as http:
        assert http.post(url, content=b"a" * 16385).status_code == 413
        assert (
            http.post(url, headers={"Origin": "https://invalid.test"}).status_code
            == 403
        )
        assert "CANARY" not in http.post(url, content=b"CANARY").text


def test_gates(live, caplog):
    url, gateway, tokens = live

    async def check(session):
        denied = await session.call_tool(
            "incident_evidence_lookup", {"incident_id": "alpha", "team": "CANARY"}
        )
        assert denied.isError and "CANARY" not in str(denied)
        assert (await session.call_tool("create_ticket", {})).isError

    asyncio.run(client(url, tokens["triage"], check))
    assert "CANARY" not in caplog.text


def test_quota_and_policy_failure(local, monkeypatch):
    from app.agentgate.core import Blocked, authenticate
    from app.agentgate.dispatch import dispatch

    gateway, tokens = local
    p = authenticate(tokens["triage"])
    monkeypatch.setattr(gateway.policy, "_query_policy", lambda *_: {})
    with pytest.raises(Blocked, match="service_unavailable"):
        dispatch(gateway, p, "incident_evidence_lookup", {"incident_id": "alpha"})
    for _ in range(30):
        gateway.charge(authenticate(tokens["other"]), "test")
    with pytest.raises(Blocked, match="rate_limited"):
        gateway.charge(authenticate(tokens["other"]), "test")
    gateway.charge(p, "test")


def test_audit_failure(local, monkeypatch):
    from app.agentgate.core import Call, authenticate
    from app.agentgate.dispatch import dispatch

    gateway, tokens = local
    original = Call.record

    def fail(self, db, outcome, reason):
        if outcome != "started":
            raise RuntimeError("audit_unavailable")
        original(self, db, outcome, reason)

    monkeypatch.setattr(Call, "record", fail)
    with pytest.raises(RuntimeError, match="audit_unavailable"):
        dispatch(
            gateway,
            authenticate(tokens["triage"]),
            "incident_evidence_lookup",
            {"incident_id": "alpha"},
        )


def seed(gateway):
    from pathlib import Path

    from app.agentgate.snapshots import ingest

    s = json.loads(Path("evals/agentgate/review.json").read_text())
    s["completed_at"] = int(time.time())
    payload = json.dumps(s)
    return ingest(gateway, payload, digest(payload), {"fictional": "alpha"})


def test_terraform(live):
    import os
    from pathlib import Path

    from app.agentgate.snapshots import Snapshot, ingest

    url, gateway, tokens = live
    path = os.getenv("AGENTGATE_INTEGRATION")
    if path:
        payload = Path(path).read_text()
        review = ingest(gateway, payload, digest(payload), {"dev": "alpha"})
    else:
        review = seed(gateway)
    assert (
        json.loads(
            Path("contracts/agentgate/terragate-review-v1.schema.json").read_text()
        )
        == Snapshot.model_json_schema()
    )

    async def check(session):
        result = await session.call_tool(
            "terraform_plan_summary", {"review_id": review.review_id}
        )
        assert not result.isError, result
        assert result.structuredContent["counts"] == {
            "creates": 2,
            "updates": 0,
            "deletes": 0,
            "replacements": 1,
        }
        assert (
            result.structuredContent["iam_risk_flagged"]
            and result.structuredContent["public_exposure_flagged"]
        )
        checked = await session.call_tool(
            "terraform_policy_check", {"review_id": review.review_id}
        )
        assert checked.structuredContent["decision"] == "blocked"
        assert {"SEC-SG-001", "SEC-IAM-001", "SEC-RDS-002"} <= {
            x["rule"] for x in checked.structuredContent["findings"]
        }
        assert review.artifact_digest not in str(checked)

    asyncio.run(client(url, tokens["release"], check))


def test_import_guards(local):
    from app.agentgate.snapshots import ingest

    gateway, _ = local
    data = seed(gateway).model_dump()
    for edit in [
        {"organization": "public-demo"},
        {"revision": 0},
        {"tags": "CANARY"},
        {"risk": "low"},
        {"organization": "foreign"},
    ]:
        encoded = json.dumps(data | edit)
        with pytest.raises(ValueError):
            ingest(
                gateway,
                encoded,
                digest(encoded),
                {"fictional": "alpha", "public-demo": "alpha"},
            )
    with pytest.raises(ValueError):
        ingest(gateway, json.dumps(data), "bad", {"fictional": "alpha"})

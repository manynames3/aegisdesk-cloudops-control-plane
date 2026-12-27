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


def request_args():
    return {
        "review_id": "review_demo",
        "expected_revision": 1,
        "idempotency_key": "one",
    }


def test_simulation_http(live):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.agentgate_review import review_router
    from app.auth import create_persona_token
    from app.models import Actor

    url, gw, tokens = live
    seed(gw)
    receipts = []

    async def submit(session):
        for _ in range(2):
            result = await session.call_tool("approval_request_create", request_args())
            assert not result.isError, result
            receipts.append(result.structuredContent)

    asyncio.run(client(url, tokens["release"], submit))
    assert receipts[0] == receipts[1] and receipts[0]["status"] == "pending"
    api = FastAPI()
    api.include_router(review_router())
    path = "/agentgate/requests/" + receipts[0]["request_id"]

    def headers(user="reviewer", team="alpha"):
        jwt = create_persona_token(Actor(user_id=user, team=team, role="manager"))
        return {"Authorization": "Bearer " + jwt}

    with TestClient(api) as http:
        assert (
            http.get(
                path, headers={"Authorization": "Bearer " + tokens["release"]}
            ).status_code
            == 401
        )
        assert http.get(path, headers=headers(team="beta")).status_code == 404
        body = {"version": 1, "action": "approve"}
        assert (
            http.post(
                path + "/decision", headers=headers("release"), json=body
            ).status_code
            == 403
        )
        assert (
            http.post(path + "/decision", headers=headers(), json=body).json()["status"]
            == "approved"
        )
        assert (
            http.post(
                path + "/simulate", headers=headers(), json={"version": 2}
            ).json()["report"]["resources_destroyed"]
            == 1
        )
        assert (
            http.post(
                path + "/simulate", headers=headers(), json={"version": 2}
            ).status_code
            == 409
        )


@pytest.mark.parametrize(
    "scenario", ["race", "replace", "expiry", "policy", "audit", "reject", "revoke"]
)
def test_simulation_transitions(local, scenario, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app.agentgate.core import authenticate, Blocked
    from app.agentgate.dispatch import dispatch
    from app.agentgate.snapshots import ingest
    from app.agentgate.simulations import Human, transition
    from app.agentgate import simulations

    gw, tokens = local
    snap = seed(gw)
    requester = authenticate(tokens["release"])
    with pytest.raises(Blocked):
        dispatch(
            gw,
            authenticate(tokens["triage"]),
            "approval_request_create",
            request_args(),
        )
    rid = dispatch(gw, requester, "approval_request_create", request_args())[
        "request_id"
    ]
    actor = Human(
        subject="other", team="alpha", role="manager", expires=int(time.time()) + 300
    )
    decision = transition(
        gw, actor, rid, 1, "reject" if scenario == "reject" else "approve"
    )
    assert decision["status"] == ("rejected" if scenario == "reject" else "approved")
    if scenario == "replace":
        payload = json.dumps(
            snap.model_dump() | {"revision": 2, "artifact_digest": "1" * 64}
        )
        ingest(gw, payload, digest(payload), {"fictional": "alpha"})
    elif scenario == "expiry":
        monkeypatch.setattr(time, "time", lambda: decision["expires"] + 1)
    elif scenario == "policy":
        gw.revision = "changed"
    elif scenario == "audit":

        def fail(*_):
            raise Blocked("audit_failed")

        monkeypatch.setattr(simulations, "event", fail)
    elif scenario == "revoke":
        import os
        from pathlib import Path

        Path(os.environ["AGENTGATE_REGISTRY"]).write_text("{}")

    def attempt(_):
        try:
            return transition(gw, actor, rid, 2, "simulate")["status"]
        except Blocked:
            return "blocked"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    with gw.connection() as db:
        count = db.execute(
            "SELECT count(*) FROM ag_events WHERE outcome='simulated'"
        ).fetchone()[0]
        assert results.count("simulated") == count == int(scenario == "race")
        if scenario == "audit":
            assert (
                db.execute("SELECT status FROM ag_requests").fetchone()[0] == "approved"
            )


def test_audit_scope(live):
    from app.agentgate.core import authenticate
    from app.agentgate.dispatch import dispatch

    url, gw, tokens = live
    for who, team in [("triage", "alpha"), ("other", "beta")]:
        dispatch(
            gw,
            authenticate(tokens[who]),
            "incident_evidence_lookup",
            {"incident_id": team},
        )

    async def query(session):
        assert [t.name for t in (await session.list_tools()).tools] == [
            "audit_log_search"
        ]
        end = int(time.time()) + 1
        args = {
            "from_utc": end - 60,
            "to_utc": end,
            "limit": 1,
            "tool": "incident_evidence_lookup",
        }
        first = (await session.call_tool("audit_log_search", args)).structuredContent
        assert first["events"][0]["outcome"] == "allowed"
        assert first["events"][0]["resource"] == digest("alpha")[:16]
        args["cursor"] = first["next_cursor"]
        second = (await session.call_tool("audit_log_search", args)).structuredContent
        assert second["next_cursor"] is None
        assert (
            await session.call_tool("audit_log_search", args | {"limit": 10})
        ).isError
        assert (
            await session.call_tool("audit_log_search", args | {"from_utc": 0})
        ).isError

    asyncio.run(client(url, tokens["audit"], query))

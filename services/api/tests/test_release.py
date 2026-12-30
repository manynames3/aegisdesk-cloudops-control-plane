"""Release invariants. External services use controlled inputs or a loopback-only emulator."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import boto3
import pytest
from app import auth, main
from app.adapters import CloudWatchIncidentAdapter
from app.auth import AuthError, create_persona_token
from app.cost_explorer import CostExplorerUnavailable, get_cost_summary
from app.models import (
    Actor,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    PolicyDecision,
    Role,
)
from app.settings import get_settings
from app.store import DemoStore, DynamoStore
from fastapi.testclient import TestClient

employee = Actor(user_id="requester", role=Role.employee, team="payments")
manager = Actor(user_id="reviewer", role=Role.manager, team="payments")


@pytest.fixture
def client():
    main.store.reset()
    return TestClient(main.app)


def headers(actor):
    return {"Authorization": f"Bearer {create_persona_token(actor)}"}


@pytest.fixture(params=["sqlite", "dynamodb"])
def backend(request, monkeypatch):
    if request.param == "sqlite":
        yield DemoStore(":memory:")
        return
    port = os.getenv("TEST_DYNAMODB_PORT")
    if not port:
        pytest.skip("Set TEST_DYNAMODB_PORT to the loopback DynamoDB Local port")
    endpoint = f"http://127.0.0.1:{int(port)}"
    # Use an explicit endpoint and inert credentials. Never load a real AWS profile.
    resource = boto3.session.Session().resource(
        "dynamodb", endpoint_url=endpoint, region_name="us-east-1",
        aws_access_key_id="local", aws_secret_access_key="local",
    )
    monkeypatch.setattr(boto3, "resource", lambda *args, **kwargs: resource)
    table = resource.create_table(
        TableName=f"release-{uuid4().hex}",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"} for key in ("pk", "sk")],
        BillingMode="PAY_PER_REQUEST",
    )
    try:
        yield DynamoStore(table.name)
    finally:
        table.delete()


def test_concurrent_quota_reservation_is_bounded(backend):
    barrier = Barrier(8)

    def reserve(_):
        barrier.wait(timeout=10)
        return backend.increment_quota(employee, limit=3)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reserve, range(8)))
    assert sorted(value for value in results if value is not None) == [1, 2, 3]
    assert backend.quota_count(employee) == 3


def test_decision_and_audit_commit_once(backend, monkeypatch):
    monkeypatch.setattr(main, "store", backend)
    approval = ApprovalRequest(
        requester=employee, resource="test", permission="read_only", reason="test",
        risk_level="high", policy_reason="test", request_id="request-1",
    )
    backend.add_approval(approval)
    path = f"/approvals/{approval.approval_id}/"
    client = TestClient(main.app)
    assert client.post(path + "approve", headers=headers(manager.model_copy(update={"user_id": employee.user_id}))).status_code == 403
    assert client.post(path + "approve", headers=headers(manager.model_copy(update={"team": "another"}))).status_code == 403
    barrier = Barrier(2)
    original = backend.get_approval

    def pending(key):
        snapshot = original(key)
        assert snapshot.status == ApprovalStatus.pending
        barrier.wait(timeout=10)
        return snapshot

    monkeypatch.setattr(backend, "get_approval", pending)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda action: client.post(path + action, headers=headers(manager)), ["approve", "deny"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert len(backend.events) == 1
    assert backend.events[0].metadata["status"] == original(approval.approval_id).status


def test_audit_pagination_and_direct_case_read(backend):
    for i in range(6):
        backend.add_event(AuditEvent(
            request_id=f"req-{i}", actor=employee, event_type="test", summary="test",
            trace_id="trace-unavailable", metadata={"padding": "x" * 200_000},
        ))
    assert len(backend.events) == 6
    case = {"team": employee.team, "incident_id": "INC-1", "version": 1}
    backend.save_case(case, 0)
    assert backend.get_case(employee.team, "INC-1") == case
    assert backend.get_case("other", "INC-1") is None
    backend.save_case({**case, "incident_id": "INC-2"}, 0)
    page, cursor = backend.case_page(employee.team, limit=1)
    assert page == [case] and cursor == "INC-1"
    following, cursor = backend.case_page(employee.team, cursor)
    assert following[0]["incident_id"] == "INC-2" and cursor is None
    with pytest.raises(ValueError, match="incident_version_conflict"):
        backend.save_case(case, 0)


def test_access_request_keeps_explicit_target_and_rejects_ambiguous_scope(client):
    def submit(target, scope="read-only", duration="2 hours"):
        response = client.post("/chat", headers=headers(employee), json={
            "message": f"I need temporary {scope} access to {target} for INC-1042. Duration: {duration}."
        })
        assert response.status_code == 200
        return response.json()

    assert submit("staging-orders-db")["tool_calls"][0]["result"]["resource"] == "staging-orders-db"
    assert submit("staging-orders-db and prod-users-db")["clarification"]["blocks_tool_call"]
    assert submit("staging-orders-db", scope="read-only and write")["clarification"]["blocks_tool_call"]
    assert submit("staging-orders-db", duration="later")["clarification"]["blocks_tool_call"]
    assert [item.resource for item in main.store.approvals] == ["staging-orders-db"]


def test_session_identity_and_no_store_headers(client):
    anonymous = client.get("/auth/me")
    assert anonymous.status_code == 401
    assert anonymous.headers["X-AegisDesk-Error-ID"] == anonymous.json()["error_id"]
    identity = client.get("/auth/me", headers=headers(manager))
    assert identity.json() == manager.model_dump(mode="json")
    assert identity.headers["Cache-Control"] == "no-store"
    token = create_persona_token(manager, expires_in_seconds=-1)
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


@pytest.mark.parametrize("key", ["AUTH_MODE", "POLICY_MODE", "STORE_BACKEND", "DATA_BOUNDARY_MODE", "COST_EXPLORER_SCOPE", "CLOUD_MODEL_KILL_SWITCH"])
def test_mistyped_environment_fails_closed(monkeypatch, key):
    monkeypatch.setenv("AEGISDESK_" + key, "typo")
    with pytest.raises(ValueError, match="invalid_"):
        get_settings()


def test_protected_auth_requires_team_and_rejects_old_personas(monkeypatch):
    monkeypatch.setenv("AEGISDESK_PERSONA_ISSUER_ENABLED", "false")
    with pytest.raises(ValueError, match="requires_cognito_or_jwks"):
        get_settings()
    for key, value in {"AUTH_MODE": "cognito", "COGNITO_USER_POOL_ID": "test", "COGNITO_CLIENT_ID": "client",
                       "JWT_ISSUER": "https://issuer.test", "POLICY_MODE": "opa"}.items():
        monkeypatch.setenv("AEGISDESK_" + key, value)
    claims = {"token_use": "id", "sub": "subject", "cognito:groups": ["manager"]}
    monkeypatch.setattr(auth, "_key_client", lambda url: SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key="test")))
    monkeypatch.setattr(auth.jwt, "decode", lambda *args, **kwargs: claims)
    with pytest.raises(AuthError, match="invalid_actor_claims"):
        auth.decode_token("test")
    claims["custom:team"] = "payments"
    assert auth.decode_token("test").team == "payments"
    claims["cognito:username"] = "aegisdesk-manager"
    with pytest.raises(AuthError, match="evaluation_personas_disabled"):
        auth.decode_token("test")


def test_persona_team_and_reset_are_restricted(client, tmp_path, monkeypatch):
    assert client.post("/auth/persona-token", json={"role": "manager", "team": "other"}).status_code == 403
    db = DemoStore(str(tmp_path / "state.db"))
    monkeypatch.setattr(main, "store", db)
    db.increment_quota(employee, limit=1)
    assert not client.get("/setup/status").json()["evaluation_state_controls"]
    for path in ["/admin/reset", "/admin/seed"]:
        assert client.post(path, headers=headers(manager.model_copy(update={"role": Role.admin}))).status_code == 404
    assert db.quota_count(employee) == 1


def test_model_denial_cannot_invoke_bedrock(client, monkeypatch):
    monkeypatch.setattr(main, "settings", replace(main.settings, enable_bedrock=True))
    monkeypatch.setattr(main.policy_engine, "evaluate_model_route", lambda *_: PolicyDecision(
        decision="deny", policy_name="model", reason="blocked", metadata={"provider": "bedrock"},
    ))
    monkeypatch.setattr(main, "maybe_generate_with_bedrock", lambda *a, **k: pytest.fail("external call"))
    reply = client.post("/chat", headers=headers(employee), json={"message": "What is the safest way to ask for help?"})
    assert reply.json()["model_route"]["external_call"] is False
    assert reply.headers["X-AegisDesk-Correlation-ID"] == reply.json()["request_id"]


def test_provider_pages_cache_and_disabled_gate(client, monkeypatch):
    calls = []

    def cost(**kwargs):
        calls.append(kwargs)
        assert kwargs["Filter"]["Tags"]["Key"] == "Project"
        metric = {"UnblendedCost": {"Amount": "2.25", "Unit": "USD"}}
        page = {"ResultsByTime": [{"Groups": [{"Keys": ["Test service"], "Metrics": metric}]}]}
        if len(calls) == 1:
            page["NextPageToken"] = "second"
        return page

    monkeypatch.setattr(boto3, "client", lambda *args, **kwargs: SimpleNamespace(get_cost_and_usage=cost))
    enabled = replace(main.settings, enable_cost_explorer=True)
    monkeypatch.setattr(main, "settings", enabled)
    prompt = {"message": "Why did our AI and cloud costs spike this week?"}
    response = client.post("/chat", headers=headers(manager), json=prompt).json()
    assert response["tool_calls"][0]["result"]["total_usd"] == 4.5
    assert calls[1]["NextPageToken"] == "second"
    assert get_cost_summary(enabled, main.store)["cache_hit"] and len(calls) == 2
    monkeypatch.setattr(main, "settings", replace(enabled, enable_cost_explorer=False))
    blocked = client.post("/chat", headers=headers(manager), json=prompt)
    assert blocked.json()["tool_calls"][0]["status"] == "blocked"
    assert "total_usd" not in blocked.text and "$4.50" not in blocked.text
    with pytest.raises(CostExplorerUnavailable):
        get_cost_summary(main.settings, main.store)


def test_cloudwatch_redaction_before_chat_and_replay(client, monkeypatch):
    message = '{"password": "two words", "note": "Bearer sensitive-value"}'

    class Logs:
        def start_query(self, **kwargs):
            assert r"INC\.123" in kwargs["queryString"]
            return {"queryId": "id"}

        def get_query_results(self, **kwargs):
            return {"status": "Complete", "results": [[
                {"field": "@message", "value": message}, {"field": "service", "value": "person@example.test"},
            ]]}

    from app import tools
    monkeypatch.setattr(tools, "incident_context_adapter", CloudWatchIncidentAdapter(log_group="test", region="us-east-1", client=Logs()))
    body = {"message": "Checkout is timing out", "context": {"incident_id": "INC.123"}}
    reply = client.post("/chat", headers=headers(employee), json=body)
    assert "REDACTED_CREDENTIAL" in reply.text
    replay = client.get(f"/requests/{reply.json()['request_id']}/replay", headers=headers(manager))
    assert replay.status_code == 200
    for value in ("two words", "sensitive-value", "person@example.test"):
        assert value not in reply.text + replay.text
        assert all(value not in event.model_dump_json() for event in main.store.events)
    body["context"]["incident_id"] = ".*"
    assert client.post("/chat", headers=headers(employee), json=body).status_code == 422

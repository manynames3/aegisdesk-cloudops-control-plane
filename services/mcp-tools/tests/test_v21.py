import json
import secrets
from pathlib import Path

import pytest
from app.agentgate.archive import seal, verify
from app.agentgate.config import Settings
from app.agentgate.core import Blocked, Principal, require_current

pytest_plugins = ["test_gateway"]


def test_seal_audit_snapshot(tmp_path):
    path = tmp_path / "archive"
    key = secrets.token_bytes(32)
    row = {
        "team": "payments",
        "id": "a",
        "request_id": "request",
        "at": 1.5,
        "subject": "anon",
        "client": "agent",
        "environment": "dev",
        "resource": None,
        "tool": "health",
        "outcome": "allowed",
        "reason": "read",
        "elapsed_ms": 4,
        "trace_id": "trace",
        "policy": "v1",
    }
    receipt = seal(path, key, "sandbox", iter([row, row | {"id": "b"}]))
    original = path.read_bytes()
    assert json.loads(original.splitlines()[-1]) == {"events": 2}
    verify(path, key, receipt)
    with pytest.raises(FileExistsError):
        seal(path, key, "sandbox", [])
    with pytest.raises(ValueError):
        verify(path, secrets.token_bytes(32), receipt)
    path.chmod(0o600)
    for data in [
        original[:-1],
        original.replace(b"allowed", b"blocked"),
        original + b"extra",
        b"".join(reversed(original.splitlines(keepends=True))),
    ]:
        path.write_bytes(data)
        with pytest.raises(ValueError):
            verify(path, key, receipt)
    with pytest.raises(ValueError):
        seal(tmp_path / "bad", key, "sandbox", [row | {"token": "CANARY"}])
    assert not (tmp_path / "bad").exists()


def test_suspension_cutoff_and_schema(local):
    gw, _ = local
    user = Principal(
        team="alpha",
        subject="service",
        client="agent",
        role="employee",
        scope="release",
        environments=["dev"],
        issued_at=5,
        expires=100,
    )
    from app.agentgate.core import digest

    with gw.connection() as db:
        require_current(db, user)
        db.execute(
            "INSERT INTO ag_access VALUES (?,?,?,?)",
            ("alpha", digest(user.subject), True, 3),
        )
        with pytest.raises(Blocked):
            require_current(db, user)
        db.execute("UPDATE ag_access SET suspended=false,cutoff=5")
        with pytest.raises(Blocked):
            require_current(db, user)
        require_current(db, user.model_copy(update={"issued_at": 6}))
        require_current(db, user.model_copy(update={"team": "beta"}))
        assert [
            r[0] for r in db.execute("SELECT version FROM ag_schema ORDER BY version")
        ] == [1, 2, 3]


@pytest.mark.parametrize("name", ["peer_per_minute", "http_per_minute"])
def test_no_unbounded_admission(name):
    cfg = json.loads(Path("ops/agentgate/self-hosted.example.json").read_text())
    with pytest.raises(ValueError):
        Settings.model_validate(cfg | {name: 0})


def test_rejection_counters_have_baselines():
    from app.agentgate.telemetry import exposition

    initial = exposition(True)
    for reason in ("admission", "overload", "quota", "storage_unavailable", "timeout"):
        assert f'agentgate_rejected_total{{outcome="{reason}"}} ' in initial

"""Run inside the disposable sandbox. Exercise independent Postgres sessions."""

import json
import time
import uuid
from concurrent.futures import ProcessPoolExecutor

from app.agentgate.core import Blocked, Gateway, Principal
from app.agentgate.database import Database
from app.agentgate.dispatch import dispatch
from app.agentgate.ops import import_incident
from app.agentgate.simulations import Human, transition
from app.agentgate.snapshots import load_current


def consume(pair):
    human, rid = pair
    try:
        return transition(Gateway(), human, rid, 2, "simulate")["status"]
    except Blocked as e:
        return str(e)


if __name__ == "__main__":
    gw = Gateway()
    if not gw.dsn or gw.config.profile != "sandbox":
        raise SystemExit("Requires sandbox")

    # The disposable database is plaintext. Never allow the self-hosted path to use it.
    try:
        Database(gw.dsn, migrate=False, require_tls=True)
    except OSError as exc:
        assert str(exc) == "database_tls_required"
    else:
        raise AssertionError("Unencrypted database session accepted")
    print("Plaintext database session rejected")

    def actor(scope, model, role):
        grant = next(g for g in gw.config.identity.grants if g.scope == scope)
        return model(
            **grant.model_dump(exclude={"label"}),
            role=role,
            expires=int(time.time()) + 300,
        )

    requester = actor("release", Principal, "employee")
    human = Human(
        subject="synthetic-race",
        client="test-harness",
        role="manager",
        team=requester.team,
        environments=("dev",),
        expires=int(time.time()) + 300,
    )
    with gw.connection() as db:
        review = load_current(db, requester.team, "review_demo")
    args = {
        "review_id": review.review_id,
        "expected_revision": review.revision,
        "idempotency_key": uuid.uuid4().hex,
    }
    rid = dispatch(gw, requester, "approval_request_create", args)["request_id"]
    transition(gw, human, rid, 1, "approve")
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(consume, [(human, rid)] * 4))
    assert sorted(results) == [
        "simulated",
        "state_changed",
        "state_changed",
        "state_changed",
    ]
    with gw.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM ag_events WHERE request_id=? AND outcome='simulated'",
                (rid,),
            ).fetchone()["n"]
            == 1
        )
    incident = {
        "incident_id": "INC-RESTORE",
        "environment": "dev",
        "severity": "high",
        "version": 2,
        "state": "success",
        "checked_at": "2025-01-01T00:00:00Z",
        "entry_count": 3,
        "runbooks": [],
    }
    import_incident(gw, "payments", json.dumps(incident))
    import_incident(gw, "payments", json.dumps(incident))
    for patch in [
        {"version": 1},
        {"environment": "prod", "version": 3},
        {"description": "CANARY"},
    ]:
        try:
            import_incident(gw, "payments", json.dumps(incident | patch))
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid incident accepted")
    print("Four consumers, one report and one committed event")

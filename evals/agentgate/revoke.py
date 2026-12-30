"""Exercise invalidation only in the disposable database after browser review."""

import time
import uuid

from app.agentgate.access import set_access
from app.agentgate.core import Blocked, Gateway, Principal
from app.agentgate.dispatch import dispatch
from app.agentgate.simulations import Human, transition
from app.agentgate.snapshots import load_current

gw = Gateway()
if not gw.dsn or gw.config.profile != "sandbox":
    raise SystemExit("Requires sandbox")


def actor(scope, model, role):
    grant = next(g for g in gw.config.identity.grants if g.scope == scope)
    return model(
        **grant.model_dump(exclude={"label"}),
        role=role,
        issued_at=int(time.time()),
        expires=int(time.time()) + 300,
    )


requester = actor("release", Principal, "employee")
reviewer = actor("reviewer", Human, "manager")
with gw.connection() as db:
    review = load_current(db, requester.team, "review_demo")
for target in [reviewer, requester]:
    args = {
        "review_id": review.review_id,
        "expected_revision": review.revision,
        "idempotency_key": uuid.uuid4().hex,
    }
    rid = dispatch(gw, requester, "approval_request_create", args)["request_id"]
    transition(gw, reviewer, rid, 1, "approve")
    set_access(gw, target.team, target.subject, True)
    set_access(gw, target.team, target.subject, False)
    time.sleep(1.1)
    reviewer = actor("reviewer", Human, "manager")
    with gw.connection() as db:
        assert (
            db.execute("SELECT status FROM ag_requests WHERE id=?", (rid,)).fetchone()[
                "status"
            ]
            == "invalidated"
        )
    try:
        transition(gw, reviewer, rid, 2, "simulate")
    except Blocked as exc:
        assert str(exc) == "state_changed"
    else:
        raise AssertionError("Resumption revived a prior approval")
print("Requester and reviewer suspensions permanently invalidated approved reports")

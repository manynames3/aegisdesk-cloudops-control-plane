"""Local reports only. No adapter, shell, apply or dispatch entry point."""

import json
import time
from typing import Literal

from pydantic import PositiveInt

from .core import (
    Blocked,
    Call,
    Contract,
    Identifier,
    Principal,
    digest,
    require_current,
)
from .database import field, placeholders
from .snapshots import MAX_AGE, Review, Snapshot, load_current


class Human(Principal):
    scope: Literal["reviewer"] = "reviewer"
    client: Identifier = "review-ui"


class Create(Review):
    expected_revision: PositiveInt
    idempotency_key: Identifier


class Receipt(Contract):
    request_id: str
    revision: int
    status: Literal[
        "pending",
        "approved",
        "rejected",
        "expired",
        "invalidated",
        "simulated",
        "withdrawn",
    ]
    expires: int
    simulation_only: Literal[True] = True


class Binding(Contract):
    renderer: Literal[1] = 1
    action: Literal["simulate_terraform_change"] = "simulate_terraform_change"
    request_id: str
    principal: Principal
    policy: str
    review: Snapshot
    expires: int

    def fingerprint(self):
        return digest(
            json.dumps(
                self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            )
        )

    def receipt(self, status):
        return Receipt(
            request_id=self.request_id,
            revision=self.review.revision,
            status=status,
            expires=self.expires,
        )


def require_release(gateway, p, review):
    if (
        gateway.authorize(p, "approval_request_create", review.environment).decision
        != "approval_required"
    ):
        raise Blocked("resource_unavailable")


def active_sql(db):
    policy = (
        "payload::jsonb ->> 'policy'"
        if hasattr(db, "conn")
        else "json_extract(payload,'$.policy')"
    )
    return f"status IN ('pending','approved') AND expires>? AND {policy}=?"


def create(call, args):
    p, gw = call.principal, call.gateway
    key = digest(json.dumps([p.team, p.subject, p.client, args.idempotency_key]))
    with gw.connection() as db:
        gw.begin(db, p.team)
        if gw.dsn:
            require_current(db, p)
        review = load_current(db, p.team, args.review_id)
        require_release(gw, p, review)
        call.environment = review.environment
        call.resource = digest(review.review_id)[:16]
        row = db.execute(
            "SELECT * FROM ag_requests WHERE retry_key=?", (key,)
        ).fetchone()
        if row:
            bound = Binding.model_validate_json(row["payload"])
            if (bound.review.review_id, bound.review.revision) != (
                args.review_id,
                args.expected_revision,
            ):
                raise Blocked("idempotency_conflict")
            if bound.review.environment not in p.environments:
                raise Blocked("resource_unavailable")
            call.environment = bound.review.environment
            call.check_deadline()
            db.execute(
                "INSERT INTO ag_retries VALUES(?,?,?,?)",
                (p.team, bound.request_id, call.request_id, time.time()),
            )
            call.record(db, "allowed", "duplicate")
            return bound.receipt(effective_status(row, bound, gw))
        if review.unknown_resources:
            raise Blocked("unknown_plan_values")
        if review.revision != args.expected_revision:
            raise Blocked("revision_changed")
        now = int(time.time())
        counts = db.execute(
            f"""SELECT
            COUNT(CASE WHEN {field(db, "principal", "subject")}=? THEN 1 END) AS by_subject,
            COUNT(CASE WHEN review_id=? THEN 1 END) AS by_review
            FROM ag_requests WHERE team=? AND {active_sql(db)}""",
            (p.subject, args.review_id, p.team, now, gw.revision),
        ).fetchone()
        if (
            counts["by_subject"] >= gw.config.pending_per_subject
            or counts["by_review"] >= gw.config.pending_per_review
        ):
            raise Blocked("too_many_pending")
        expiry = min(
            now + gw.config.simulation_ttl, review.completed_at + MAX_AGE, p.expires
        )
        if expiry <= now:
            raise Blocked("stale_snapshot")
        bound = Binding(
            request_id=call.request_id,
            principal=p,
            policy=gw.revision,
            review=review,
            expires=expiry,
        )
        call.check_deadline()
        db.execute(
            """INSERT INTO ag_requests(id,team,review_id,retry_key,status,version,binding,payload,expires)
                     VALUES (?,?,?,?,'pending',1,?,?,?)""",
            (
                call.request_id,
                p.team,
                args.review_id,
                key,
                bound.fingerprint(),
                bound.model_dump_json(),
                expiry,
            ),
        )
        call.record(db, "pending", "simulation_only")
        return bound.receipt("pending")


def event(gateway, db, row, actor, outcome, reason):
    bound = Binding.model_validate_json(row["payload"])
    call = Call(gateway, actor, "simulation_review")
    call.environment = bound.review.environment
    call.request_id = row["id"]
    call.resource = digest(row["review_id"])[:16]
    call.record(db, outcome, reason)


def invalidate(gateway, db, team, review_id):
    rows = db.execute(
        """SELECT * FROM ag_requests WHERE team=? AND review_id=?
                       AND status IN ('pending','approved')""",
        (team, review_id),
    ).fetchall()
    for row in rows:
        importer = Human(
            subject="importer",
            role="admin",
            team=team,
            expires=int(time.time()) + 1,
            client="operator",
            environments=(
                Binding.model_validate_json(row["payload"]).review.environment,
            ),
        )
        invalidate_request(gateway, db, row, importer, "revision_changed")


def invalidate_request(gateway, db, row, actor, reason):
    db.execute(
        "UPDATE ag_requests SET status='invalidated',version=version+1 WHERE id=?",
        (row["id"],),
    )
    event(gateway, db, row, actor, "invalidated", reason)


def effective_status(row, bound, gw):
    status = row["status"]
    if status in {"pending", "approved"}:
        if bound.policy != gw.revision or bound.fingerprint() != row["binding"]:
            return "invalidated"
        if time.time() >= bound.expires:
            return "expired"
    return status


def view(row, gw):
    bound = Binding.model_validate_json(row["payload"])
    return {
        **bound.receipt(effective_status(row, bound, gw)).model_dump(),
        "version": row["version"],
        "requester_label": gw.label(bound.principal),
        "requester": digest(bound.principal.subject)[:16],
        "team": row["team"],
        "binding": row["binding"][:16],
        "report": json.loads(row["report"]) if row["report"] else None,
        "review": bound.review.model_dump(
            exclude={"organization", "artifact_digest", "policy"}
        ),
    }


def find(db, human, request_id):
    row = db.execute(
        f"""SELECT * FROM ag_requests WHERE team=? AND id=?
        AND {field(db, "review", "environment")} IN ({placeholders(human.environments)})""",
        (human.team, request_id, *human.environments),
    ).fetchone()
    if not row:
        raise Blocked("resource_unavailable")
    return row


def transition(gw, human, request_id, version, action):
    with gw.connection() as db:
        gw.begin(db, human.team)
        if gw.dsn:
            require_current(db, human)
        row = find(db, human, request_id)
        bound = Binding.model_validate_json(row["payload"])
        if human.subject == bound.principal.subject:
            raise Blocked("independent_reviewer_required")
        expected = "approved" if action in {"simulate", "withdraw"} else "pending"
        if row["version"] != version or effective_status(row, bound, gw) != expected:
            raise Blocked("state_changed")
        if (
            bound.request_id != request_id
            or bound.principal.team != human.team
            or bound.review != load_current(db, human.team, row["review_id"])
        ):
            raise Blocked("revision_changed")
        if gw.authorize(human, action, bound.review.environment).decision != "allow":
            raise Blocked("review_forbidden")
        if action in {"approve", "simulate"}:
            if gw.dsn:
                require_current(db, bound.principal)
            if not gw.active(bound.principal):
                raise Blocked("requester_revoked")
            require_release(gw, bound.principal, bound.review)
        status = {
            "approve": "approved",
            "reject": "rejected",
            "simulate": "simulated",
            "withdraw": "withdrawn",
        }[action]
        report = None
        if action == "simulate":
            report = json.dumps(
                {
                    "simulation_only": True,
                    "changes": bound.review.counts.model_dump(),
                    "net_resources": bound.review.counts.creates
                    - bound.review.counts.deletes,
                    "resources_destroyed": bound.review.counts.deletes
                    + bound.review.counts.replacements,
                    "policy_decision": bound.review.decision,
                    "infrastructure_modified": False,
                }
            )
        result = db.execute(
            """UPDATE ag_requests SET status=?, version=version+1,reviewer=COALESCE(reviewer,?),report=?
                          WHERE id=? AND version=? AND status=? AND expires>? AND binding=?""",
            (
                status,
                digest(human.subject)[:16],
                report,
                request_id,
                version,
                expected,
                time.time(),
                bound.fingerprint(),
            ),
        )
        if result.rowcount != 1:
            raise Blocked("state_changed")
        event(gw, db, row, human, status, action)
        return view(find(db, human, request_id), gw)

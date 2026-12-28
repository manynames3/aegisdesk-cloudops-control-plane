"""Operator-controlled review exchange and the two scoped Terraform reads."""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, PositiveInt, TypeAdapter

from .core import Blocked, Contract, Environment, Gateway, Identifier, digest

SHA = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Count = Annotated[int, Field(ge=0, le=1000000)]
Risk = Literal["info", "low", "medium", "high", "critical"]
Decision = Literal["blocked", "accepted_risk", "passed"]
MAX_AGE = 86400


class Counts(Contract):
    creates: Count
    updates: Count
    deletes: Count
    replacements: Count


class Finding(Contract):
    rule: str = Field(
        pattern=r"^(SEC|REL|GOV|COST)-[A-Z0-9]{1,12}(-[A-Z]{1,12})?-[0-9]{3}$"
    )
    resource: str = Field(pattern=r"^r[1-9][0-9]{0,5}$")
    severity: Risk


class Snapshot(Contract):
    schema_version: Literal[1]
    organization: Identifier
    review_id: Identifier
    revision: PositiveInt
    completed_at: PositiveInt
    environment: Environment
    policy: SHA
    artifact_digest: SHA
    decision: Decision
    risk: Risk
    iam_changes: Count
    unknown_resources: Count
    counts: Counts
    findings: list[Finding] = Field(max_length=1000)


class Review(Contract):
    review_id: Identifier


class Summary(Contract):
    source: Literal["terragate_snapshot"] = "terragate_snapshot"
    revision: int
    completed_at: int
    age_seconds: int
    stale: bool
    environment: Environment
    iam_changes: Count
    unknown_resources: Count
    counts: Counts
    risk: Risk
    public_exposure_flagged: bool
    iam_risk_flagged: bool


class Checked(Contract):
    source: Literal["terragate_snapshot"] = "terragate_snapshot"
    revision: int
    completed_at: int
    unknown_resources: Count
    stale: bool
    policy_revision: str
    decision: Decision | Literal["incomplete"]
    findings: list[Finding]
    truncated: bool


def load_current(db, team, review_id):
    row = db.execute(
        """SELECT payload FROM ag_reviews WHERE team=? AND review_id=?
                     ORDER BY revision DESC LIMIT 1""",
        (team, review_id),
    ).fetchone()
    if not row:
        raise Blocked("resource_unavailable")
    return Snapshot.model_validate_json(row["payload"], strict=True)


def ingest(gateway, data, checksum, mapping):
    if len(data) > 262144 or digest(data) != checksum:
        raise ValueError("invalid_artifact")
    review = Snapshot.model_validate_json(data, strict=True)
    if review.organization == "public-demo" or review.organization not in mapping:
        raise ValueError("unmapped_org")
    team = TypeAdapter(Identifier).validate_python(mapping[review.organization])
    if review.completed_at > time.time():
        raise ValueError("invalid_clock")
    with gateway.connection() as db:
        gateway.begin(db, team)
        try:
            previous = load_current(db, team, review.review_id)
        except Blocked:
            previous = None
        if previous:
            if previous == review:
                return review
            if (
                previous.revision >= review.revision
                or previous.organization != review.organization
                or previous.completed_at > review.completed_at
            ):
                raise ValueError("revision_conflict")
        if previous:
            from .simulations import invalidate

            invalidate(gateway, db, team, review.review_id)
        db.execute(
            "INSERT INTO ag_reviews VALUES (?,?,?,?)",
            (team, review.review_id, review.revision, review.model_dump_json()),
        )
    return review


def read(call, args):
    with call.gateway.connection() as db:
        review = load_current(db, call.principal.team, args.review_id)
    if (
        call.gateway.authorize(call.principal, call.tool, review.environment).decision
        != "allow"
    ):
        raise Blocked("resource_unavailable")
    call.environment = review.environment
    call.resource = digest(args.review_id)[:16]
    return review


def summary(call, args):
    review = read(call, args)
    age = int(time.time()) - review.completed_at
    rules = {f.rule for f in review.findings}
    return Summary(
        revision=review.revision,
        completed_at=review.completed_at,
        age_seconds=age,
        stale=age >= MAX_AGE,
        environment=review.environment,
        counts=review.counts,
        iam_changes=review.iam_changes,
        unknown_resources=review.unknown_resources,
        risk=review.risk,
        public_exposure_flagged=bool(
            rules & {"SEC-SG-001", "SEC-RDS-001", "SEC-S3-ACL-001", "SEC-S3-POLICY-001"}
        ),
        iam_risk_flagged=any(r.startswith("SEC-IAM-") for r in rules),
    )


def check(call, args):
    review = read(call, args)
    return Checked(
        revision=review.revision,
        completed_at=review.completed_at,
        policy_revision=review.policy[:16],
        unknown_resources=review.unknown_resources,
        stale=time.time() - review.completed_at >= MAX_AGE,
        decision="incomplete"
        if review.unknown_resources and review.decision == "passed"
        else review.decision,
        findings=sorted(
            review.findings,
            key=lambda f: ("critical", "high", "medium", "low", "info").index(
                f.severity
            ),
        )[:80],
        truncated=len(review.findings) > 80,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    with args.file.open("r") as src:
        snapshot = ingest(
            Gateway(),
            src.read(262145),
            args.sha256,
            json.loads(os.environ["AGENTGATE_ORGS"]),
        )
    print(snapshot.review_id, snapshot.revision)

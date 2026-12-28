"""Operator-only maintenance. No administrative tools are exposed over MCP."""

import argparse
import json
import sys
import time
from pathlib import Path

from pydantic import PositiveInt, ValidationError

from .core import Blocked, Gateway, Identifier, digest
from .dispatch import Evidence
from .snapshots import MAX_AGE, ingest, load_current


class Incident(Evidence):
    incident_id: Identifier
    version: PositiveInt
    runbooks: list[Identifier]


def import_incident(gw, team, data):
    if (
        not gw.dsn
        or len(data) > 32768
        or not any(g.team == team for g in gw.config.identity.grants)
    ):
        raise ValueError("invalid_incident_scope")
    item = Incident.model_validate_json(data, strict=True)
    if (item.state == "never_checked") != (item.checked_at is None):
        raise ValueError("invalid_evidence_state")
    if item.checked_at and (
        item.checked_at.tzinfo is None or item.checked_at.timestamp() > time.time()
    ):
        raise ValueError("invalid_clock")
    payload = json.dumps(
        {
            "team": team,
            "version": item.version,
            "environment": item.environment,
            "severity": item.severity,
            "evidence_state": item.state,
            "evidence_checked_at": item.checked_at.isoformat()
            if item.checked_at
            else None,
            "entry_count": item.entry_count,
            "runbooks": [{"doc_id": name} for name in item.runbooks],
        }
    )
    with gw.connection() as db:
        gw.begin(db, team)
        old = db.get_case(team, item.incident_id)
        if old == json.loads(payload):
            return
        if old and (
            old["version"] >= item.version or old["environment"] != item.environment
        ):
            raise ValueError("incident_conflict")
        db.execute(
            """INSERT INTO ag_incidents VALUES (?,?,?,?)
            ON CONFLICT(team,incident_id) DO UPDATE SET payload=excluded.payload,version=excluded.version""",
            (team, item.incident_id, item.version, payload),
        )


def seed(gw):
    if gw.config.profile != "sandbox":
        raise SystemExit("Requires sandbox profile")
    fixture = json.loads(Path("review.json").read_text())
    now = int(time.time())
    fixture["completed_at"] = now - 60
    import_incident(
        gw,
        "payments",
        json.dumps(
            {
                "incident_id": "INC-PAYMENTS",
                "environment": "dev",
                "severity": "high",
                "version": 1,
                "state": "never_checked",
                "checked_at": None,
                "entry_count": 0,
                "runbooks": [],
            }
        ),
    )
    with gw.connection() as db:
        try:
            existing = load_current(db, "payments", fixture["review_id"])
            if now - existing.completed_at < MAX_AGE - 900:
                return
            fixture["revision"] = existing.revision + 1
        except Blocked:
            pass
    data = json.dumps(fixture)
    ingest(gw, data, digest(data), {"fictional": "payments"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation",
        choices=[
            "seed",
            "prune",
            "doctor",
            "import-incident",
            "migrate",
            "suspend",
            "resume",
        ],
    )
    parser.add_argument("--team")
    parser.add_argument("--subject")
    args = parser.parse_args()
    if args.operation == "migrate":
        from .config import load
        from .database import Database

        config = load()
        if config.profile != "self-hosted":
            raise SystemExit("Requires self-hosted configuration")
        Database(config.dsn(), require_tls=True)
        print("Schema ready")
        raise SystemExit(0)
    gw = Gateway()
    if args.operation in {"suspend", "resume"}:
        from .access import set_access

        try:
            set_access(gw, args.team, args.subject, args.operation == "suspend")
        except ValueError:
            raise SystemExit(
                "Supply the exact team and subject of a configured grant"
            ) from None
        print("Access state committed")
    elif args.operation == "seed":
        seed(gw)
    elif args.operation == "import-incident":
        try:
            import_incident(gw, args.team, sys.stdin.buffer.read(32769))
        except (ValueError, ValidationError):
            raise SystemExit("Invalid incident or revision conflict") from None
    elif args.operation == "prune":
        print("Audit rows removed", gw.prune())
    else:
        if not gw.ready():
            raise SystemExit("Gateway unavailable")
        if any(not s.configured() for s in gw.config.sources.values()):
            raise SystemExit("Missing connector credential")
        print(gw.config.profile, "ready", gw.revision[:16])

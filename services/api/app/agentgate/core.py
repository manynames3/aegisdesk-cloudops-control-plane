"""The MCP listener and the human review API share this policy boundary."""

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..models import Actor, Role
from ..policy_engine import PolicyEngine
from ..store import DemoStore
from . import telemetry

Environment = Literal["dev", "staging", "prod"]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Principal(Contract):
    subject: Identifier
    client: Identifier
    team: Identifier
    role: Role
    scope: Literal["triage", "release", "audit"]
    environments: tuple[Environment, ...] = Field(min_length=1)
    expires: int

    def actor(self):
        return Actor(user_id=self.subject, team=self.team, role=self.role)


class Blocked(Exception):
    """Only fixed server-defined codes may be returned to a client."""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def authenticate(token: str) -> Principal:
    grants = json.loads(Path(os.environ["AGENTGATE_REGISTRY"]).read_text())
    entry = grants.get(digest(token)) if len(token) >= 32 else None
    if not entry:
        raise Blocked("unauthorized")
    principal = Principal.model_validate(entry)
    if principal.expires <= time.time():
        raise Blocked("unauthorized")
    return principal


class Gateway:
    def __init__(self):
        self.policy = PolicyEngine()
        if (
            self.policy.mode != "opa_subprocess"
            or self.policy.settings.store_backend != "sqlite"
        ):
            raise RuntimeError("AgentGate requires local OPA and SQLite")
        self.store = DemoStore()
        self.revision = self.policy_digest()
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS ag_requests (
              id TEXT PRIMARY KEY, team TEXT NOT NULL, review_id TEXT NOT NULL,
              retry_key TEXT UNIQUE NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
              binding TEXT NOT NULL, payload TEXT NOT NULL, expires INTEGER NOT NULL,
              reviewer TEXT, report TEXT);
            CREATE INDEX IF NOT EXISTS ag_queue ON ag_requests(team,status,expires);
            CREATE TABLE IF NOT EXISTS ag_reviews (
              team TEXT, review_id TEXT, revision INTEGER, payload TEXT NOT NULL,
              PRIMARY KEY(team,review_id,revision));
            CREATE TABLE IF NOT EXISTS ag_events (
              id TEXT PRIMARY KEY, request_id TEXT NOT NULL, team TEXT NOT NULL,
              environment TEXT, at REAL NOT NULL, subject TEXT NOT NULL, client TEXT NOT NULL,
              tool TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL, elapsed_ms INTEGER NOT NULL,
              trace_id TEXT NOT NULL, policy TEXT NOT NULL, resource TEXT);
            CREATE TABLE IF NOT EXISTS ag_cursors (
              token TEXT PRIMARY KEY,binding TEXT NOT NULL,at REAL,id TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS ag_budget (
              bucket TEXT, window INTEGER, used INTEGER, PRIMARY KEY(bucket,window));
            CREATE INDEX IF NOT EXISTS ag_team_time ON ag_events(team,at,id);
            CREATE INDEX IF NOT EXISTS ag_request ON ag_events(team,request_id);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.store.db_path, timeout=0.5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def policy_digest(self):
        root = Path(self.policy.settings.opa_policy_path)
        return digest(
            "".join(digest(p.read_text()) for p in sorted(root.rglob("*.rego")))
        )

    def charge(self, principal, operation):
        # Both counters commit together. A rejected client cannot burn its team's budget.
        window = int(time.time()) // 60
        subject = digest(
            json.dumps([principal.team, principal.subject, principal.client])
        )
        budgets = [(subject, 30), ("team:" + principal.team, 120)]
        if operation == "approval_request_create":
            budgets.append(
                ("simulation:" + principal.team + ":" + principal.subject, 5)
            )
        with self.connection() as db:
            db.execute("DELETE FROM ag_budget WHERE window < ?", (window - 1,))
            for key, limit in budgets:
                change = db.execute(
                    """INSERT INTO ag_budget VALUES(?,?,1)
                    ON CONFLICT(bucket,window) DO UPDATE SET used=used+1 WHERE used < ?""",
                    (key, window, limit),
                )
                if not change.rowcount:
                    raise Blocked("rate_limited")

    def authorize(self, principal, tool, environment, team=None):
        if principal.expires <= time.time() or self.policy_digest() != self.revision:
            raise Blocked("authorization_expired")
        with telemetry.tracer.start_as_current_span(
            "agentgate.policy", record_exception=False
        ):
            result = self.policy._query_policy(
                "/v1/data/aegisdesk/agentgate/decision",
                {
                    "role": principal.role.value,
                    "scope": principal.scope,
                    "tool": tool,
                    "team": principal.team,
                    "resource_team": team or principal.team,
                    "environment": environment,
                    "environments": list(principal.environments),
                },
            )
        return self.policy._policy_decision(result, "agentgate")

    def ready(self):
        probe = Principal(
            subject="probe",
            client="probe",
            team="probe",
            role=Role.employee,
            scope="triage",
            environments=("dev",),
            expires=int(time.time()) + 5,
        )
        return (
            self.authorize(probe, "incident_evidence_lookup", "dev").decision == "allow"
            and self.authorize(probe, "incident_evidence_lookup", "prod").decision
            == "deny"
            and self.store.ready()
        )


class Call:
    def __init__(self, gateway, principal, tool):
        self.gateway, self.principal, self.tool = gateway, principal, tool
        self.request_id = uuid4().hex
        self.started = time.monotonic()
        self.environment = None
        self.resource = None
        self.trace_id = (
            f"{telemetry.trace.get_current_span().get_span_context().trace_id:032x}"
        )
        if not int(self.trace_id, 16):
            self.trace_id = self.request_id

    def check_deadline(self):
        if (
            time.monotonic() - self.started >= 5
            or self.principal.expires <= time.time()
        ):
            raise Blocked("deadline_exceeded")

    def record(self, db, outcome, reason):
        p = self.principal
        db.execute(
            "INSERT INTO ag_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                self.request_id,
                p.team,
                self.environment,
                time.time(),
                digest(p.subject)[:16],
                digest(p.client)[:16],
                self.tool,
                outcome,
                reason,
                round(1000 * (time.monotonic() - self.started)),
                self.trace_id,
                self.gateway.revision,
                self.resource,
            ),
        )

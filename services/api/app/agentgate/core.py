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
from ..policy_engine import PolicyEngine, PolicyUnavailable
from ..store import DemoStore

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
        if self.policy.mode != "opa_subprocess" or self.policy.settings.store_backend != "sqlite":
            raise RuntimeError("AgentGate requires local OPA and SQLite")
        self.store = DemoStore()
        with self.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS ag_events (
              id TEXT PRIMARY KEY, request_id TEXT NOT NULL, team TEXT NOT NULL,
              environment TEXT, at REAL NOT NULL, subject TEXT NOT NULL, client TEXT NOT NULL,
              tool TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL, elapsed_ms INTEGER NOT NULL);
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

    def authorize(self, principal, tool, environment, team=None):
        result = self.policy._query_policy("/v1/data/aegisdesk/agentgate/decision", {
            "role": principal.role.value, "scope": principal.scope, "tool": tool,
            "team": principal.team, "resource_team": team or principal.team,
            "environment": environment, "environments": list(principal.environments),
        })
        return self.policy._policy_decision(result, "agentgate")

    def ready(self):
        probe = Principal(subject="probe", client="probe", team="probe", role=Role.employee,
                          scope="triage", environments=("dev",), expires=0)
        return (self.authorize(probe, "incident_evidence_lookup", "dev").decision == "allow"
                and self.authorize(probe, "incident_evidence_lookup", "prod").decision == "deny"
                and self.store.ready())


class Call:
    def __init__(self, gateway, principal, tool):
        self.gateway, self.principal, self.tool = gateway, principal, tool
        self.request_id = uuid4().hex
        self.started = time.monotonic()
        self.environment = None

    def record(self, db, outcome, reason):
        p = self.principal
        db.execute("INSERT INTO ag_events VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (uuid4().hex, self.request_id, p.team, self.environment, time.time(),
                    digest(p.subject)[:16], digest(p.client)[:16], self.tool,
                    outcome, reason, round(1000 * (time.monotonic() - self.started))))

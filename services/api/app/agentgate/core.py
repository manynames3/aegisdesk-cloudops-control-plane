"""The MCP listener and the human review API share this policy boundary."""

import hashlib
import json
import os
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, TypeAdapter, ValidationError

from ..models import Role
from ..policy_engine import PolicyEngine
from . import telemetry
from .config import Env as Environment
from .config import Name as Identifier
from .config import Strict as Contract
from .config import load
from .database import Database, take_budget
from .identity import Verifier


class Principal(Contract):
    subject: Identifier
    client: Identifier
    team: Identifier
    role: Role
    scope: Literal["triage", "release", "audit"]
    environments: tuple[Environment, ...] = Field(min_length=1)
    expires: int
    issued_at: int = Field(default=0, exclude_if=lambda v: v == 0)


class Blocked(Exception):
    """Only fixed server-defined codes may be returned to a client."""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def require_current(db, actor):
    row = db.execute(
        "SELECT suspended,cutoff FROM ag_access WHERE team=? AND subject=?",
        (actor.team, digest(actor.subject)),
    ).fetchone()
    if row and (row["suspended"] or actor.issued_at <= row["cutoff"]):
        raise Blocked("credential_revoked")


_registry = TypeAdapter(
    dict[Annotated[str, Field(pattern="^[0-9a-f]{64}$")], Principal]
)


def registry():
    try:
        return _registry.validate_json(
            Path(os.environ["AGENTGATE_REGISTRY"]).read_bytes(), strict=True
        )
    except (KeyError, OSError, ValidationError):
        raise OSError("registry_unavailable") from None


def authenticate(token: str) -> Principal:
    grants = registry()
    principal = grants.get(digest(token)) if 32 <= len(token) <= 512 else None
    if not principal or principal.expires <= time.time():
        raise Blocked("unauthorized")
    return principal


@lru_cache(maxsize=256)
def _file_hash(path, signature):
    return digest(path.read_text())


class Gateway(Database):
    def __init__(self):
        self.config = load()
        self.verifier = Verifier(self.config) if self.config.identity else None
        self.policy = PolicyEngine()
        if (
            self.policy.mode != "opa_subprocess"
            or self.policy.settings.store_backend != "sqlite"
        ):
            raise RuntimeError("AgentGate requires local OPA and an isolated store")
        self.revision = self.policy_digest()
        super().__init__(
            self.config.dsn(),
            migrate=self.config.profile != "self-hosted",
            require_tls=self.config.profile == "self-hosted",
        )

    def policy_digest(self):
        root = Path(self.policy.settings.opa_policy_path)
        hashes = []
        for p in sorted(root.rglob("*.rego")):
            st = p.stat()
            hashes.append(
                _file_hash(p, (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
            )
        return digest("".join(hashes))

    def grant(self, p):
        if self.verifier:
            return next(
                (
                    g
                    for g in self.config.identity.grants
                    if g.subject == p.subject
                    and g.client == p.client
                    and g.team == p.team
                    and g.scope == p.scope
                    and set(g.environments) == set(p.environments)
                ),
                None,
            )
        return None

    def active(self, p):
        if self.verifier:
            return self.grant(p) is not None
        return any(
            g.expires > time.time()
            and g.model_dump(exclude={"expires"}) == p.model_dump(exclude={"expires"})
            for g in registry().values()
        )

    def label(self, p):
        grant = self.grant(p)
        return grant.label if grant else None

    def prune(self):
        cutoff = time.time() - self.config.retention_days * 86400
        with self.connection() as db:
            db.execute("DELETE FROM ag_cursors WHERE expires<=?", (time.time(),))
            db.execute("DELETE FROM ag_retries WHERE at<?", (cutoff,))
            return db.execute("DELETE FROM ag_events WHERE at<?", (cutoff,)).rowcount

    def charge(self, principal, operation):
        # Both counters commit together. A rejected client cannot burn its team's budget.
        window = int(time.time()) // 60
        subject = digest(
            json.dumps([principal.team, principal.subject, principal.client])
        )
        budgets = [
            (subject, self.config.calls_per_minute),
            ("team:" + principal.team, self.config.team_per_minute),
        ]
        if operation == "approval_request_create":
            budgets.append(
                ("simulation:" + principal.team + ":" + principal.subject, 5)
            )
        with self.connection() as db:
            db.execute('DELETE FROM ag_budget WHERE "window" < ?', (window - 1,))
            for key, limit in budgets:
                if not take_budget(db, key, window, limit):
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
        try:
            if self.verifier:
                self.verifier.keys_now()
            elif not any(g.expires > time.time() for g in registry().values()):
                return False
            if not super().ready(
                check_runtime_role=self.config.profile == "self-hosted"
            ):
                return False
        except (OSError, sqlite3.Error):
            return False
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

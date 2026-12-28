"""Independent human-only routes. Registered explicitly on the protected API."""

import json
import os
import sqlite3
import time
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import PositiveInt, TypeAdapter

from .agentgate import access, telemetry
from .agentgate.admission import Admission, Busy
from .agentgate.audit import Search, health, search
from .agentgate.core import Blocked, Call, Contract, Environment, Gateway, Identifier
from .agentgate.database import field, placeholders
from .agentgate.simulations import Human, active_sql, find, transition, view
from .auth import require_manager_or_admin
from .models import Actor
from .policy_engine import PolicyUnavailable


class Version(Contract):
    version: PositiveInt


class Decision(Version):
    action: Literal["approve", "reject", "withdraw"]


def review_router(gateway=None):
    gw = gateway or Gateway()
    grants = TypeAdapter(
        dict[Identifier, dict[Identifier, list[Environment]]]
    ).validate_json(os.getenv("AGENTGATE_REVIEW_GRANTS", "{}"))
    router = APIRouter(prefix="/agentgate", tags=["AgentGate simulations"])

    admission = Admission()

    async def oauth_human(request: Request):
        values = request.headers.getlist("authorization")
        if len(values) != 1 or not values[0].startswith("Bearer "):
            raise HTTPException(401, "missing_bearer_token")
        try:
            return await admission.verify(
                values[0][7:],
                partial(
                    access.verify,
                    gw,
                    request.client.host if request.client else "",
                    reviewer=True,
                ),
            )
        except Busy:
            telemetry.reject("admission")
            raise HTTPException(429, "rate_limited") from None
        except Blocked:
            telemetry.reject("unauthorized")
            raise HTTPException(401, "invalid_token") from None
        except access.AccessUnavailable:
            telemetry.reject("storage_unavailable")
            raise HTTPException(503, "service_unavailable") from None
        except OSError:
            telemetry.reject("identity_unavailable")
            raise HTTPException(503, "identity_unavailable") from None

    def local_human(actor: Annotated[Actor, Depends(require_manager_or_admin)]):
        envs = grants.get(actor.team, {}).get(actor.user_id)
        if not envs:
            raise HTTPException(403, "review_forbidden")
        return Human(
            environments=tuple(dict.fromkeys(envs)),
            subject=actor.user_id,
            role=actor.role,
            team=actor.team,
            expires=int(time.time()) + 10,
        )

    def reviewer(
        human: Annotated[Human, Depends(oauth_human if gw.verifier else local_human)],
    ):
        try:
            if gw.verifier:
                gw.charge(human, "review")
            allowed = tuple(
                env
                for env in human.environments
                if gw.authorize(human, "review_queue", env).decision == "allow"
            )
            if not allowed:
                raise HTTPException(403, "review_forbidden")
            yield human.model_copy(update={"environments": allowed})
        except Blocked as exc:
            code = str(exc)
            if code == "rate_limited":
                telemetry.reject("quota")
                raise HTTPException(429, "rate_limited") from None
            status = (
                404
                if code == "resource_unavailable"
                else 403
                if code in {"independent_reviewer_required", "review_forbidden"}
                else 409
            )
            raise HTTPException(status, code) from None
        except (sqlite3.Error, OSError):
            telemetry.reject("storage_unavailable")
            raise HTTPException(503, "review_unavailable") from None
        except (PolicyUnavailable, ValueError):
            raise HTTPException(503, "review_unavailable") from None

    Reviewer = Annotated[Human, Depends(reviewer)]

    @router.get("/requests")
    def queue(human: Reviewer, response: Response, after: Identifier | None = None):
        with gw.connection() as db:
            # Anchor on a scoped row, never accept an arbitrary offset or foreign ID.
            sql = f"""WITH visible AS (
                SELECT *, CASE WHEN {active_sql(db)} THEN 0 ELSE 1 END AS priority
                FROM ag_requests WHERE team=? AND
                {field(db, "review", "environment")} IN ({placeholders(human.environments)})
            ) SELECT * FROM visible """
            params = [time.time(), gw.revision, human.team, *human.environments]
            if after:
                sql += "WHERE (priority,expires,id) > (SELECT priority,expires,id FROM visible WHERE id=?) "
                params.append(after)
            rows = db.execute(
                sql + "ORDER BY priority,expires,id LIMIT 51", params
            ).fetchall()
            if len(rows) > 50:
                response.headers["X-Next-Cursor"] = rows[49]["id"]
            return [view(row, gw) for row in rows[:50]]

    @router.get("/workspace")
    def workspace(human: Reviewer):
        return {
            "organization": gw.config.organization,
            "profile": gw.config.profile,
            "team": human.team,
            "environments": human.environments,
            "database": "PostgreSQL" if gw.dsn else "SQLite",
            "identity": "OpenID Connect" if gw.verifier else "Local credentials",
            "retention_days": gw.config.retention_days,
            "policy": gw.revision[:16],
            "sources": [
                {
                    "name": name,
                    "kind": source.kind,
                    "environment": source.environment,
                    "configured": source.configured(),
                }
                for name, source in gw.config.sources.items()
                if source.team == human.team
                and source.environment in human.environments
            ],
        }

    @router.get("/requests/{request_id}")
    def detail(request_id: Identifier, human: Reviewer):
        with gw.connection() as db:
            return view(find(db, human, request_id), gw)

    def change(human, request_id, version, action):
        try:
            return transition(gw, human, request_id, version, action)
        except Blocked as exc:
            # The failed transaction rolled back. Correlate only with IDs owned by this team.
            call = Call(gw, human, "simulation_review")
            with gw.connection() as db:
                if str(exc) != "resource_unavailable":
                    row = find(db, human, request_id)
                    call.request_id = request_id
                    call.environment = json.loads(row["payload"])["review"][
                        "environment"
                    ]
                call.record(db, "blocked", str(exc))
            raise

    @router.post("/requests/{request_id}/decision")
    def decide(request_id: Identifier, body: Decision, human: Reviewer):
        return change(human, request_id, body.version, body.action)

    @router.post("/requests/{request_id}/simulate")
    def simulate(request_id: Identifier, body: Version, human: Reviewer):
        return change(human, request_id, body.version, "simulate")

    def trace_reader(human: Reviewer):
        allowed = tuple(
            env
            for env in human.environments
            if gw.authorize(human, "review_trace", env).decision == "allow"
        )
        if not allowed:
            raise HTTPException(403, "review_forbidden")
        return human.model_copy(update={"environments": allowed})

    @router.get("/health")
    def dashboard(human: Annotated[Human, Depends(trace_reader)]):
        return health(gw, human)

    @router.post("/trace")
    def trace(body: Search, human: Annotated[Human, Depends(trace_reader)]):
        call = Call(gw, human, "review_trace")
        page = search(call, body)
        with gw.connection() as db:
            call.record(db, "allowed", "read")
        return page

    return router

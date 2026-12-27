"""Independent human-only routes. Registered explicitly on the protected API."""

import json
import os
import sqlite3
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import PositiveInt, TypeAdapter

from .agentgate.audit import Search, health, search
from .agentgate.core import Blocked, Call, Contract, Environment, Gateway, Identifier
from .agentgate.simulations import Human, find, transition, view
from .auth import require_manager_or_admin
from .models import Actor
from .policy_engine import PolicyUnavailable


class Version(Contract):
    version: PositiveInt


class Decision(Version):
    action: Literal["approve", "reject"]


def review_router():
    gw = Gateway()
    grants = TypeAdapter(
        dict[Identifier, dict[Identifier, list[Environment]]]
    ).validate_json(os.getenv("AGENTGATE_REVIEW_GRANTS", "{}"))
    router = APIRouter(prefix="/agentgate", tags=["AgentGate simulations"])

    def reviewer(actor: Annotated[Actor, Depends(require_manager_or_admin)]):
        envs = grants.get(actor.team, {}).get(actor.user_id)
        if not envs:
            raise HTTPException(403, "review_forbidden")
        human = Human(
            environments=tuple(dict.fromkeys(envs)),
            subject=actor.user_id,
            role=actor.role,
            team=actor.team,
            expires=int(time.time()) + 10,
        )
        try:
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
            status = (
                404
                if code == "resource_unavailable"
                else 403
                if code in {"independent_reviewer_required", "review_forbidden"}
                else 409
            )
            raise HTTPException(status, code) from None
        except (sqlite3.Error, PolicyUnavailable, OSError, ValueError):
            raise HTTPException(503, "review_unavailable") from None

    Reviewer = Annotated[Human, Depends(reviewer)]

    @router.get("/requests")
    def queue(human: Reviewer):
        with gw.connection() as db:
            rows = db.execute(
                """SELECT * FROM ag_requests WHERE team=?
                AND json_extract(payload,'$.review.environment') IN (SELECT value FROM json_each(?))
                ORDER BY expires DESC,rowid DESC LIMIT 50""",
                (human.team, json.dumps(human.environments)),
            )
            return [view(row, gw) for row in rows]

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

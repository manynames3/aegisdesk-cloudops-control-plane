"""Independent human-only routes. Registered explicitly on the protected API."""

import sqlite3
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import PositiveInt

from .agentgate.audit import Search, search
from .agentgate.core import Blocked, Call, Contract, Gateway, Identifier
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
    router = APIRouter(prefix="/agentgate", tags=["AgentGate simulations"])

    def reviewer(actor: Annotated[Actor, Depends(require_manager_or_admin)]):
        human = Human(
            subject=actor.user_id,
            role=actor.role,
            team=actor.team,
            expires=int(time.time()) + 10,
        )
        try:
            if gw.authorize(human, "review_queue", "dev").decision != "allow":
                raise HTTPException(403, "review_forbidden")
            yield human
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
                ORDER BY expires DESC,rowid DESC LIMIT 50""",
                (human.team,),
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
                if db.execute(
                    "SELECT 1 FROM ag_requests WHERE team=? AND id=?",
                    (human.team, request_id),
                ).fetchone():
                    call.request_id = request_id
                call.record(db, "blocked", str(exc))
            raise

    @router.post("/requests/{request_id}/decision")
    def decide(request_id: Identifier, body: Decision, human: Reviewer):
        return change(human, request_id, body.version, body.action)

    @router.post("/requests/{request_id}/simulate")
    def simulate(request_id: Identifier, body: Version, human: Reviewer):
        return change(human, request_id, body.version, "simulate")

    @router.post("/trace")
    def trace(body: Search, human: Reviewer):
        if gw.authorize(human, "review_trace", "dev").decision != "allow":
            raise HTTPException(403, "review_forbidden")
        call = Call(gw, human, "review_trace")
        page = search(call, body)
        with gw.connection() as db:
            call.record(db, "allowed", "read")
        return page

    return router

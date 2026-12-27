from datetime import datetime
from typing import Literal, NamedTuple

from pydantic import Field, ValidationError

from ..knowledge_base import DOCUMENTS
from .core import Blocked, Call, Contract, Environment, Identifier


class IncidentInput(Contract):
    incident_id: Identifier


class Evidence(Contract):
    version: int
    environment: Environment
    severity: Literal["low", "medium", "high", "critical"]
    state: Literal["never_checked", "empty", "unavailable", "stale", "success"]
    checked_at: datetime | None
    entry_count: int = Field(ge=0)
    runbooks: list[str]


def incident(call, args):
    p = call.principal
    case = call.gateway.store.get_case(p.team, args.incident_id)
    if not case or call.gateway.authorize(p, call.tool, case["environment"], case["team"]).decision != "allow":
        raise Blocked("resource_unavailable")
    call.environment = case["environment"]
    checked = case.get("evidence_checked_at")
    entries = (case.get("evidence") or {}).get("context", {}).get("entries", [])
    refs = {book.get("doc_id") for book in case.get("runbooks", [])}
    return Evidence(version=case["version"], environment=call.environment, severity=case["severity"],
                    state=case["evidence_state"] if checked else "never_checked", checked_at=checked,
                    entry_count=len(entries), runbooks=[d.doc_id for d in DOCUMENTS.values() if d.doc_id in refs])


class Tool(NamedTuple):
    description: str
    inputs: type[Contract]
    outputs: type[Contract]
    handle: object


TOOLS = {
    "incident_evidence_lookup": Tool("Read stored incident evidence counts and freshness.", IncidentInput, Evidence, incident),
}


def visible(gateway, p, name):
    return gateway.authorize(p, name, p.environments[0]).decision == "allow"


def dispatch(gateway, p, name, arguments):
    spec = TOOLS.get(name)
    call = Call(gateway, p, name if spec else "unknown")
    try:
        with gateway.connection() as db:
            call.record(db, "started", "received")
        if not spec or not visible(gateway, p, name):
            raise Blocked("scope_denied")
        try:
            args = spec.inputs.model_validate(arguments, strict=True)
        except ValidationError:
            raise Blocked("invalid_arguments") from None
        result = spec.outputs.model_validate(spec.handle(call, args))
        with gateway.connection() as db:
            call.record(db, "allowed", "read")
        return result.model_dump(mode="json")
    except Exception as exc:
        code = str(exc) if isinstance(exc, Blocked) else "service_unavailable"
        with gateway.connection() as db:
            call.record(db, "blocked", code)
        raise Blocked(code) from None

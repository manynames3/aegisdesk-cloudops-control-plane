import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Literal, NamedTuple

from pydantic import Field, ValidationError

from ..knowledge_base import DOCUMENTS
from . import audit, connectors, simulations, snapshots, telemetry
from .core import Blocked, Call, Contract, Environment, Identifier, digest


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
    if (
        not case
        or call.gateway.authorize(
            p, call.tool, case["environment"], case["team"]
        ).decision
        != "allow"
    ):
        raise Blocked("resource_unavailable")
    call.resource = digest(args.incident_id)[:16]
    call.environment = case["environment"]
    checked = case.get("evidence_checked_at")
    entries = (case.get("evidence") or {}).get("context", {}).get("entries", [])
    refs = {book.get("doc_id") for book in case.get("runbooks", [])}
    return Evidence(
        version=case["version"],
        environment=call.environment,
        severity=case["severity"],
        state=case["evidence_state"] if checked else "never_checked",
        checked_at=checked,
        entry_count=case["entry_count"] if call.gateway.dsn else len(entries),
        runbooks=[d.doc_id for d in DOCUMENTS.values() if d.doc_id in refs],
    )


class Tool(NamedTuple):
    description: str
    inputs: type[Contract]
    outputs: type[Contract]
    handle: Callable


TOOLS = {
    "aws_alarm_summary": Tool(
        "Count alarms from a configured local CloudWatch export.",
        connectors.Lookup,
        connectors.Alarms,
        connectors.read,
    ),
    "github_pr_risk_summary": Tool(
        "Summarize the first page of changed files in a configured repository.",
        connectors.PullRequest,
        connectors.Risk,
        connectors.read,
    ),
    "k8s_workload_health": Tool(
        "Read workload readiness and missing checks in one namespace.",
        connectors.Lookup,
        connectors.Workload,
        connectors.read,
    ),
    "k8s_incident_timeline": Tool(
        "Read recent Kubernetes event times, rollout revisions and unavailable replicas.",
        connectors.Lookup,
        connectors.Timeline,
        connectors.read,
    ),
    "audit_log_search": Tool(
        "Search sanitized AgentGate events for your team in a 24-hour window.",
        audit.Search,
        audit.Page,
        audit.search,
    ),
    "approval_request_create": Tool(
        "Request independent review of a simulated change report. Never applies changes.",
        simulations.Create,
        simulations.Receipt,
        simulations.create,
    ),
    "terraform_plan_summary": Tool(
        "Summarize stored Terraform changes and risk flags.",
        snapshots.Review,
        snapshots.Summary,
        snapshots.summary,
    ),
    "terraform_policy_check": Tool(
        "Read deterministic findings from a completed TerraGate review.",
        snapshots.Review,
        snapshots.Checked,
        snapshots.check,
    ),
    "incident_evidence_lookup": Tool(
        "Read stored incident evidence counts and freshness.",
        IncidentInput,
        Evidence,
        incident,
    ),
}


def visible(gateway, p, name):
    if name in connectors.KINDS and not connectors.available(gateway, p, name):
        return False
    expected = "approval_required" if name == "approval_request_create" else "allow"
    return gateway.authorize(p, name, p.environments[0]).decision == expected


def dispatch(gateway, p, name, arguments):
    with telemetry.tracer.start_as_current_span(
        "agentgate.call", record_exception=False
    ) as span:
        call = Call(gateway, p, name if name in TOOLS else "unknown")
        span.set_attribute("agentgate.request_id", call.request_id)
        outcome = "service_unavailable"
        try:
            result = execute(call, arguments)
            outcome = (
                result["status"] if name == "approval_request_create" else "allowed"
            )
            return result
        except Blocked as exc:
            outcome = str(exc)
            raise
        finally:
            elapsed = round((time.monotonic() - call.started) * 1000)
            labels = {"tool": call.tool, "outcome": outcome}
            span.set_attributes(labels)
            telemetry.calls.add(1, labels)
            telemetry.latency.record(elapsed, labels)
            telemetry.log.info(
                "%s.%s",
                call.tool,
                outcome,
                extra={
                    "duration_ms": elapsed,
                    "trace_id": call.trace_id,
                    "correlation_id": call.request_id,
                },
            )


def execute(call, arguments):
    gateway, p, name = call.gateway, call.principal, call.tool
    spec = TOOLS.get(name)
    try:
        with gateway.connection() as db:
            call.record(db, "started", "received")
        gateway.charge(p, name)
        if not spec or not visible(gateway, p, name):
            raise Blocked("scope_denied")
        try:
            args = spec.inputs.model_validate(arguments, strict=True)
        except ValidationError:
            raise Blocked("invalid_arguments") from None
        with telemetry.tracer.start_as_current_span(
            "agentgate.lookup", record_exception=False
        ):
            result = spec.outputs.model_validate(spec.handle(call, args))
        if name == "approval_request_create":
            # Receipt and final event have already committed atomically.
            return result.model_dump(mode="json")
        call.check_deadline()
        if len(json.dumps(result.model_dump(mode="json"), indent=2).encode()) > 28000:
            raise Blocked("result_too_large")
        with gateway.connection() as db:
            call.record(db, "allowed", "read")
        return result.model_dump(mode="json")
    except Exception as exc:  # noqa: BLE001 - scrub internal errors and record a safe denial
        code = str(exc) if isinstance(exc, Blocked) else "service_unavailable"
        with gateway.connection() as db:
            call.record(db, "blocked", code)
        raise Blocked(code) from None

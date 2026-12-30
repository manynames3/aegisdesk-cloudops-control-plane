"""Bounded read adapters. The operator pins the service and tenant, never the caller."""

import json
import ssl
import time
from typing import Literal

import httpx
from pydantic import Field

from .config import trust
from .core import Blocked, Contract, Identifier, digest


class Lookup(Contract):
    source: Identifier


class PullRequest(Lookup):
    number: int = Field(ge=1, le=999999999)


class Alarms(Contract):
    total: int
    alarming: int
    insufficient_data: int
    truncated: bool


class Workload(Contract):
    pods: int
    ready: int
    restarts: int
    missing_probes: int
    missing_requests: int
    missing_limits: int
    desired: int
    available: int
    warning_events: int
    truncated: bool


class Timeline(Contract):
    events: list[tuple[int, Literal["warning", "normal"]]]
    rollout_revisions: list[int]
    unavailable_replicas: int
    truncated: bool


class Risk(Contract):
    changed_files: int
    infrastructure: int
    sensitive_paths: int
    tests_in_page: bool
    truncated: bool


KINDS = {
    "aws_alarm_summary": "aws",
    "k8s_workload_health": "kubernetes",
    "k8s_incident_timeline": "kubernetes",
    "github_pr_risk_summary": "github",
}


def available(gw, p, name):
    return any(
        s.team == p.team and s.environment in p.environments and s.kind == KINDS[name]
        for s in gw.config.sources.values()
    )


def fetch(source, path):
    headers = {"Accept-Encoding": "identity"}
    deadline = time.monotonic() + 2.5
    if source.token_env or source.in_cluster:
        token = source.credential()
        if not token:
            raise Blocked("connector_unavailable")
        headers["Authorization"] = "Bearer " + token
    try:
        with httpx.stream(
            "GET",
            source.endpoint.rstrip("/") + path,
            headers=headers,
            timeout=2,
            trust_env=False,
            verify=ssl.create_default_context(cafile="/var/run/agentgate/kube/ca.crt")
            if source.in_cluster
            else trust(source.private_ca),
            follow_redirects=False,
        ) as r:
            r.raise_for_status()
            payload = bytearray()
            if r.headers.get("Content-Encoding", "identity") != "identity":
                raise Blocked("invalid_evidence")
            for chunk in r.iter_raw():
                if time.monotonic() >= deadline:
                    raise Blocked("connector_unavailable")
                if len(payload) + len(chunk) > 2097152:
                    raise Blocked("connector_too_large")
                payload.extend(chunk)
            return json.loads(payload)
    except (httpx.HTTPError, ValueError, RecursionError):
        raise Blocked("connector_unavailable") from None


def read(call, args):
    gw, p = call.gateway, call.principal
    src = gw.config.sources.get(args.source)
    if (
        not src
        or src.kind != KINDS[call.tool]
        or gw.authorize(p, call.tool, src.environment, src.team).decision != "allow"
    ):
        raise Blocked("resource_unavailable")
    call.environment = src.environment
    call.resource = digest(args.model_dump_json())[:16]
    if src.kind == "aws":
        return alarms(src)
    if src.kind == "github":
        return risk(src, args.number)
    return workload(call, src)


def alarms(src):
    # Local CloudWatch export service only. No AWS SDK or AWS credentials.
    data = fetch(src, "/alarms")
    states = [a["StateValue"] for a in data["MetricAlarms"]]
    return Alarms(
        total=len(states),
        alarming=states.count("ALARM"),
        insufficient_data=states.count("INSUFFICIENT_DATA"),
        truncated=bool(data.get("NextToken")),
    )


def risk(src, number):
    files = fetch(src, f"/repos/{src.target}/pulls/{number}/files?per_page=100")
    if not isinstance(files, list) or len(files) > 100:
        raise Blocked("invalid_evidence")
    paths = [f["filename"].lower() for f in files]
    return Risk(
        changed_files=len(paths),
        infrastructure=sum(
            x.endswith((".tf", ".tfvars")) or x.startswith(("infra/", "helm/", "k8s/"))
            for x in paths
        ),
        sensitive_paths=sum(
            any(
                k in x
                for k in (
                    "secret",
                    "iam",
                    "auth",
                    ".env",
                    ".github/workflows/",
                    "policies/",
                )
            )
            for x in paths
        ),
        tests_in_page=any("test" in x or ".spec." in x for x in paths),
        truncated=len(paths) == 100,
    )


def workload(call, src):
    pages = []

    def listing(api, resource):
        call.check_deadline()
        page = fetch(src, f"/{api}/namespaces/{src.target}/{resource}?limit=100")
        items = page["items"]
        if not isinstance(items, list) or len(items) > 100:
            raise Blocked("invalid_evidence")
        pages.append(bool(page.get("metadata", {}).get("continue")))
        return items

    events = listing("api/v1", "events")
    deploy = listing("apis/apps/v1", "deployments")
    desired = sum(d["spec"].get("replicas", 1) for d in deploy)
    available_count = sum(
        d.get("status", {}).get("availableReplicas", 0) for d in deploy
    )
    if call.tool == "k8s_incident_timeline":
        from datetime import datetime

        points = []
        for e in events:
            stamp = (
                e.get("lastTimestamp")
                or e.get("eventTime")
                or e["metadata"]["creationTimestamp"]
            )
            points.append(
                (
                    int(datetime.fromisoformat(stamp).timestamp()),
                    "warning" if e.get("type") == "Warning" else "normal",
                )
            )
        revisions = [
            int(
                d["metadata"]
                .get("annotations", {})
                .get("deployment.kubernetes.io/revision", "0")
            )
            for d in deploy
        ]
        return Timeline(
            events=sorted(points, reverse=True)[:30],
            rollout_revisions=sorted(revisions),
            unavailable_replicas=sum(
                max(
                    0,
                    d["spec"].get("replicas", 1)
                    - d.get("status", {}).get("availableReplicas", 0),
                )
                for d in deploy
            ),
            truncated=any(pages) or len(points) > 30,
        )
    pods = listing("api/v1", "pods")
    containers = [c for pod in pods for c in pod["spec"]["containers"]]
    return Workload(
        pods=len(pods),
        ready=sum(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in pod.get("status", {}).get("conditions", [])
            )
            for pod in pods
        ),
        restarts=sum(
            c["restartCount"]
            for pod in pods
            for c in pod.get("status", {}).get("containerStatuses", [])
        ),
        missing_probes=sum(
            not c.get("readinessProbe") or not c.get("livenessProbe")
            for c in containers
        ),
        missing_requests=sum(
            not c.get("resources", {}).get("requests") for c in containers
        ),
        missing_limits=sum(
            not c.get("resources", {}).get("limits") for c in containers
        ),
        desired=desired,
        available=available_count,
        warning_events=sum(e.get("type") == "Warning" for e in events),
        truncated=any(pages),
    )

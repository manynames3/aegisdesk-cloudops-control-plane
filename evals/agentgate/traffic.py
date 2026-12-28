"""Runs inside a disposable client pod with only the synthetic test client credential."""

import concurrent.futures
import ssl
import sys
import time
from pathlib import Path

import httpx

issuer = "https://login.default.svc:8443/realms/agentgate"
ctx = ssl.create_default_context(cafile="/trust/ca.crt")
auth = httpx.post(
    issuer + "/protocol/openid-connect/token",
    verify=ctx,
    trust_env=False,
    data={
        "grant_type": "client_credentials",
        "client_id": "ag-triage",
        "client_secret": Path("/client/triage").read_text(),
    },
)
auth.raise_for_status()
headers = {
    "Authorization": "Bearer " + auth.json()["access_token"],
    "Host": "gateway.example.test",
    "Accept": "application/json, text/event-stream",
}
client = httpx.Client(
    timeout=6,
    headers=headers,
    trust_env=False,
    limits=httpx.Limits(max_keepalive_connections=0),
)


def rpc(name, **arguments):
    begin = time.monotonic()
    response = client.post(
        "http://gate:9187/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    response.raise_for_status()
    result = response.json()["result"]
    if result.get("isError"):
        raise RuntimeError(result["content"][0]["text"])
    return result["structuredContent"], round(1000 * (time.monotonic() - begin))


def check():
    health, _ = rpc("k8s_workload_health", source="shop")
    timeline, _ = rpc("k8s_incident_timeline", source="shop")
    assert health["pods"] >= 1 and health["ready"] < health["pods"]
    assert timeline["rollout_revisions"] and timeline["events"]
    assert timeline["unavailable_replicas"] >= 1
    print(
        "Kubernetes checks passed",
        health["pods"],
        "pods",
        timeline["unavailable_replicas"],
        "unavailable",
    )
    if len(sys.argv) > 2:
        summary, _ = rpc(
            "github_pr_risk_summary", source="repo", number=int(sys.argv[2])
        )
        assert summary["changed_files"] > 0 and summary["infrastructure"] > 0
        print("GitHub pull request", summary)


def load():
    # A new connection per call forces kube-proxy to select a ready endpoint.
    start = time.monotonic()
    samples = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for tick in range(120):
            time.sleep(max(0, start + tick - time.monotonic()))
            samples.extend(
                pool.submit(rpc, "k8s_workload_health", source="shop")
                for _ in range(12 if 15 <= tick < 30 else 6)
            )
    results = [f.result() for f in samples]
    assert len(results) == 810
    assert all(item["pods"] for item, _ in results)
    times = sorted(t for _, t in results)
    print(
        "Kubernetes via MCP:",
        len(times),
        "successes, p50",
        times[404],
        "ms p95",
        times[769],
        "ms worst",
        times[-1],
        "ms",
    )
    assert times[769] < 2000 and times[-1] < 5000


if sys.argv[1] == "limits":
    first, second = sys.argv[2:]
    statuses = [
        client.get(
            f"http://{target}:9187/mcp", headers={"X-Forwarded-For": f"192.0.2.{i}"}
        ).status_code
        for i, target in enumerate((first, second, first, second), 1)
    ]
    assert statuses == [405, 405, 429, 429], statuses
    print("Shared admission statuses", statuses)
elif sys.argv[1] == "load":
    load()
else:
    check()

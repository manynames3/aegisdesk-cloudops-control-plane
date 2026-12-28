"""Exercise the running demo with the MCP Python SDK. No human credential required."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(role, token):
    review = {"review_id": "review_demo"}
    simulation = {**review, "expected_revision": 1, "idempotency_key": "walkthrough"}
    end = int(time.time()) + 60
    cases = {
        "triage": [
            ("incident_evidence_lookup", {"incident_id": "INC-PAYMENTS"}, None),
            (
                "incident_evidence_lookup",
                {"incident_id": "INC-PLATFORM"},
                "resource_unavailable",
            ),
            ("terraform_plan_summary", review, None),
            ("terraform_policy_check", review, None),
            ("approval_request_create", simulation, "scope_denied"),
        ],
        "release": [("approval_request_create", simulation, None)],
        "audit": [
            (
                "audit_log_search",
                {"from_utc": end - 3600, "to_utc": end, "outcome": "blocked"},
                None,
            )
        ],
    }
    checks = cases[role]
    async with (
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token}, trust_env=False
        ) as http,
        streamable_http_client("http://127.0.0.1:9187/mcp", http_client=http) as (
            reader,
            writer,
            _,
        ),
        ClientSession(reader, writer) as session,
    ):
        init = await session.initialize()
        print(
            json.dumps(
                {
                    "role": role,
                    "protocol": init.protocolVersion,
                    "tools": [t.name for t in (await session.list_tools()).tools],
                }
            )
        )
        for name, arguments, expected in checks:
            result = await session.call_tool(name, arguments)
            if result.isError != bool(expected) or (
                expected and result.content[0].text != expected
            ):
                raise RuntimeError("unexpected outcome for " + name)
            print(
                json.dumps(
                    {
                        "role": role,
                        "tool": name,
                        "arguments": arguments,
                        "outcome": expected or "allowed",
                        "result": result.structuredContent,
                    }
                )
            )


def sandbox_path(path):
    """Match Seatbelt's kernel path even across APFS volume aliases."""
    import fcntl

    fd = os.open(path, os.O_RDONLY)
    try:
        resolved = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        return os.fsdecode(resolved.partition(b"\0")[0])
    finally:
        os.close(fd)


def launch(root, roles):
    """The trusted launcher passes one token via stdin to each isolated SDK process."""
    script = Path(__file__).resolve()
    if sys.platform == "darwin":
        command = [
            "/usr/bin/sandbox-exec",
            "-D",
            f"EXEC={sandbox_path(sys.executable)}",
            "-D",
            f"PYTHON={sandbox_path(sys.base_prefix)}",
            "-D",
            f"VENV={sandbox_path(sys.prefix)}",
            "-D",
            f"CLIENT={sandbox_path(script)}",
            "-f",
            str(script.with_suffix(".sb")),
            sys.executable,
            "-IB",
            str(script),
        ]
        env = {"PATH": "/usr/bin:/bin"}
    elif sys.platform == "linux":
        image = "agentgate-sdk:2.0.0"
        subprocess.run(
            [
                "docker",
                "build",
                "-t",
                image,
                "-f",
                "scripts/AgentGateClient.Dockerfile",
                ".",
            ],
            check=True,
            cwd=script.parents[1],
            stdout=sys.stderr,
        )
        command = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--network=host",
            "--pids-limit=64",
            "--memory=256m",
            image,
        ]
        env = None
    else:
        raise SystemExit("No isolated SDK runtime for this platform")
    for role in roles:
        token = (root / "agents" / (role + ".token")).read_bytes()
        subprocess.run(
            [*command, "--worker", role, str(root)], input=token, env=env, check=True
        )


def check_boundary(root):
    if sys.platform == "linux" and (
        os.getuid() == 0
        or not os.statvfs("/").f_flag & os.ST_RDONLY
        or Path("/var/run/docker.sock").exists()
    ):
        raise SystemExit(
            "Expected an unprivileged read-only worker without a Docker socket"
        )
    # Fail before reading the client token if a reviewer/server file is accessible.
    for path in [
        root / "reviewer.token",
        root / "metrics.token",
        root / "server" / "registry.json",
        root / "server" / "demo.db",
        *(
            root / "agents" / (role + ".token")
            for role in ("triage", "release", "other", "audit")
        ),
    ]:
        try:
            with path.open("rb"):
                raise SystemExit("Client isolation check failed")
        except (PermissionError, FileNotFoundError):
            continue


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    roles = ("triage", "release", "audit")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--role", choices=roles)
    parser.add_argument("--worker", choices=roles, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        check_boundary(args.directory)
        asyncio.run(run(args.worker, sys.stdin.read().strip()))
    else:
        launch(args.directory.resolve(), [args.role] if args.role else roles)

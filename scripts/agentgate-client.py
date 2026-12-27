"""Exercise the running demo with the MCP Python SDK. No human credential required."""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(root):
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
    for role, checks in cases.items():
        token = (root / (role + ".token")).read_text().strip()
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    asyncio.run(run(parser.parse_args().directory))

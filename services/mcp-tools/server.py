from __future__ import annotations

from typing import Literal

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("aegisdesk-cloudops-tools")


@mcp.tool()
def create_ticket(title: str, team: str, severity: Literal["low", "medium", "high"] = "medium") -> dict:
    """Create a local support ticket payload for the governed CloudOps workflow."""
    return {
        "source": "local_preview",
        "title": title,
        "team": team,
        "severity": severity,
        "status": "preview",
    }


@mcp.tool()
def request_temporary_read_only_access(user_id: str, team: str, resource: str, reason: str) -> dict:
    """Preview a request locally. No approval is submitted or access granted."""
    return {
        "source": "local_preview",
        "requester": user_id,
        "team": team,
        "resource": resource,
        "permission": "read_only",
        "status": "preview",
        "reason": reason,
        "expires_in": "2h",
    }


@mcp.tool()
def lookup_cost_summary(period: str = "last_7_days") -> dict:
    """Cost evidence requires an authorized request through the control plane."""
    return {"period": period, "status": "unavailable", "error": "authenticated_api_required"}


@mcp.tool()
def search_runbook(query: str) -> dict:
    """Search a small local runbook corpus for incident triage."""
    return {
        "query": query,
        "matches": [
            {
                "title": "Checkout timeout triage",
                "summary": "Check recent deploys, upstream payment latency, database pool saturation, and error budgets.",
            }
        ],
    }


if __name__ == "__main__":
    mcp.run()

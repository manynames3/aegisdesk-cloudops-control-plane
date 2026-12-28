# ADR 014 · Shared AgentGate MCP deployment

[ADR 013](013-agentgate-mcp.md) describes the local profile. For the shared profile we use a dedicated Streamable HTTP service behind an operator-managed HTTPS ingress. Keep the MCP endpoint, reviewer API and browser console on the same origin. Verify the configured issuer, audience, subject and client before applying server-side grants and OPA policy. Only the separate reviewer audience can reach review operations.

The shared gateway uses PostgreSQL for approval state, retry bindings, audit events, quotas and scoped evidence. A single transaction commits the simulated report and its audit event. This deployment has no DynamoDB or Lambda dependency. Keep schema ownership, evidence import and retention privileges separate from the listener. The runtime verifies TLS and checks its effective grants during readiness. Database owners remain trusted, so operators archive audit evidence independently.

Replicas share tool budgets through the database. Admission limits and key caches remain local to each listener. Size connection pools for rolling deployments and apply aggregate limits at ingress. Operators supply the identity provider, secret distribution, egress controls, database availability and recovery procedures. See the [deployment checklist](../releases/agentgate-v2.0.0.md).

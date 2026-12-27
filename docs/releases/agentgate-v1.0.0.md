# AgentGate MCP v1.0.0

AgentGate brings governed MCP access to the local AegisDesk workspace. Five tools expose stored incident evidence, Terraform summaries, TerraGate findings, requests for simulated change reports and a searchable audit trail. The gateway has no infrastructure write tools.

## Try the review workflow

From the repository root on macOS or Linux, use Python 3.12, Node 22, npm, Bash and curl.

```sh
npm run demo:agentgate
```

Open [Approvals](http://127.0.0.1:3187) and choose the temporary `reviewer.token` file. Inspect a fictional public SSH rule and a database replacement. Approve one simulation, generate its report and follow the request through the audit explorer. The original Terraform decision remains blocked. Stop the launcher with Ctrl-C to discard the workspace.

## What the gateway enforces

- OPA evaluates the authenticated role, team, scope and environment. A client can request a simulation. Only a separate authorized human can approve it.
- Each approval binds the exact review, artifact digest, policy revision and requester. Changes invalidate pending approvals. Consumption and the audit event commit together.
- The SDK walkthrough isolates each role in a macOS sandbox or a read-only Linux Docker container. The operator dashboard shows recent calls, throttling and latency. Optional Prometheus rules monitor readiness and failures.
- The MCP server reports version 1.0.0. The TerraGate exchange uses schema v1. AegisDesk and its hosted services retain their own versions.

## Evidence and limits

Run `npm run smoke:agentgate` and `npm run evals:agentgate` locally. The [CI workflow](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/workflows/ci.yml) also exercises the pinned TerraGate checkout, isolated clients, Chrome and Prometheus. Its `agentgate-controls` artifact records case results, commit and evidence digests.

This release targets loopback and local SQLite with fictional data. The operator and host are trusted. The demo needs no cloud credentials. Hosted OAuth, DynamoDB support for the gateway, live infrastructure access and external alert delivery are outside this release. Existing AegisDesk deployment and stdio paths stay separate.

For rollback, stop the demo. On a persistent local instance, stop the listener, disable review routes, revoke credentials and retain the SQLite file for investigation. Do not reuse existing approvals after changing policy or evidence.

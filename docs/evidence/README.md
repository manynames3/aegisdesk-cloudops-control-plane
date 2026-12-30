# Product Evidence

## AgentGate MCP

Start with the [local sandbox](../../README.md#quickstart). The screenshots below follow one fictional Terraform review from a pending request to a simulated report and an audit trace. The [browser test](../../apps/web/tests/agentgate-v2.cjs) verifies that concurrent attempts consume a single approval only once.

[Review queue](screenshots/agentgate-v2.png) · [Mobile approval](screenshots/agentgate-v2-mobile.png) · [Report](screenshots/agentgate-v2-report.png) · [Audit trail](screenshots/agentgate-v2-trace.png) · [Workspace settings](screenshots/agentgate-v2-workspace.png)

[Reproduce the screenshots](../../README.md#reliability-tests) · [Inspect the v2.1 CI run](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52412356279) · [Check deployment requirements](../releases/agentgate-v2.1.0.md)

## AegisDesk workspace

[Incident queue](screenshots/incident-queue-controlled-desktop.png) · [Tablet timeline](screenshots/incident-timeline-controlled-tablet.png) · [Jira action review](screenshots/incident-actions-controlled-desktop.png)

## Walkthrough

1. [Start the workspace locally](../../README.md#local-run) and open AegisDesk.
2. Switch to the `Admin` role and click `Seed`.
3. Open `Governance` to show audit events, cost estimates, redactions, denied actions, pending approvals, and tool calls.
4. Switch to `Employee`, open `Chat`, and run the access request prompt.
5. Switch to `Manager`, open `Approvals`, and show the pending scoped access decision.

## Screenshots

![Policy-aware chat](screenshots/policy-aware-chat.png)

![Governance dashboard](screenshots/governance-dashboard.png)

![Manager approvals](screenshots/manager-approvals.png)

![Control evaluations](screenshots/evaluations.png)

## Live Operations

- [Live operations evidence](live-operations.md): GitHub OIDC deploy role, Lambda log retention and sample logs, AWS Budget guardrail, and API Gateway throttling.

## Boundary

The app does not modify cloud resources directly through chat tools. The hosted environment uses low-cost AWS resources provisioned by Terraform, calls Bedrock and Cost Explorer only through policy-gated paths, and includes a configurable budget guardrail.

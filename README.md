![AegisDesk and AgentGate MCP. Give agents evidence. Keep control of changes.](docs/assets/aegisdesk.svg)

<p align="center">
  <a href="#quickstart"><strong>Run locally</strong></a> ·
  <a href="#reliability-tests"><strong>Test results</strong></a> ·
  <a href="docs/integrations/agentgate-v2.md#install-in-an-existing-environment"><strong>Self-host</strong></a>
</p>

# AgentGate MCP and AegisDesk

**Give your coding agent enough access to explain an incident. Keep control of what changes.**

A deployment stalls. A Terraform plan is blocked. Before anyone retries, your team needs to know what changed, which workloads are unhealthy and which rule stopped the rollout.

**AgentGate MCP** gives Codex and Claude Code read-only access to GitHub change summaries, Kubernetes diagnostics and Terraform findings. Scoped OAuth and Open Policy Agent limit what each team can see. **[AegisDesk](#aegisdesk-incident-workspace)** gives on-call engineers a shared place to collect evidence and review a response.

A reviewer can authorize one simulated impact report. In a [four-way race for one approval](#one-approval-four-attempts), **one report succeeded and three retries were blocked**. The plan stayed blocked. AgentGate has no infrastructure write tools.

<p align="center">
  <a href="https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/workflows/ci.yml"><img alt="Continuous integration on main" src="https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="docs/releases/agentgate-v2.1.0.md"><img alt="AgentGate MCP 2.1" src="https://img.shields.io/badge/AgentGate-2.1-007D70"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-244952"></a>
</p>

[![AgentGate review queue for the payments team showing two creates, one replacement and 11 policy findings.](docs/evidence/screenshots/agentgate-v2.png)](docs/evidence/screenshots/agentgate-v2.png)

## Quickstart

**Start with the controls.** With Python 3.12 and npm installed, run `npm run evals:agentgate` from the repository root. The first run downloads dependencies and OPA. The local tests use fictional evidence and require no cluster or model API.

**Try the review console.** Follow the steps below to see a blocked plan and trace a one-time approval.

The sandbox starts a gateway, Keycloak and PostgreSQL with fictional data. **No cloud account, API keys or AI subscription required.**

Use macOS or Linux with Python 3.12, Node.js 22, npm and Docker Compose v2. The verification command exercises all nine tools and leaves a request for review.

```sh
git clone https://github.com/manynames3/aegisdesk-cloudops-control-plane.git
cd aegisdesk-cloudops-control-plane
./agentgate up
./agentgate verify
```

1. **Inspect the request.** Open the [review console](http://127.0.0.1:9187/gateway). Sign in as `reviewer` using the password file printed at startup. Select the pending `review_demo` request.
2. **Check the risk.** Look for one replacement and 11 findings, including broad IAM permissions and public database access. AgentGate reads [sanitized TerraGate findings](docs/integrations/agentgate.md#terragate-exchange) and keeps raw plan values out of the conversation.
3. **Approve one simulation.** Choose **Approve simulation → Generate report → View request trace**. Match the request ID to the decision and the report.

Run `./agentgate down` to stop the sandbox. It keeps the local database for your next session.

<details>
<summary><strong>Connect Codex or another MCP client</strong></summary>

Register the server once. Start Codex from the same shell. Only the triage role is needed for the example below.

```sh
export AGENTGATE_TOKEN="$(./agentgate token triage)"
codex mcp add agentgate --url http://127.0.0.1:9187/mcp --bearer-token-env-var AGENTGATE_TOKEN
codex mcp list
```

> Use AgentGate to inspect `review_demo`. How many resources would be replaced? Cite the policy rule IDs behind the block and tell me what the evidence leaves uncertain.

Sandbox tokens expire after 15 minutes. Repeat the export and restart the client to renew. Keep reviewer credentials out of agent workspaces. The [connection guide](docs/integrations/agentgate-v2.md#connect-an-agent) covers Streamable HTTP, role selection and all nine tools.

</details>

<details>
<summary><strong>Prefer a five-tool demo without Docker?</strong></summary>

Stop the team sandbox first. Both launchers use port 9187. With Python 3.12, Node.js 22, npm, Bash and curl installed, run `npm run demo:agentgate` from the checkout. Open [Approvals](http://127.0.0.1:3187) and select `reviewer.token` from the temporary folder printed in the terminal. Press Ctrl-C in that terminal to stop the demo and remove its temporary workspace.

[Codex CLI](docs/integrations/agentgate.md#codex-cli) · [Claude Code](docs/integrations/agentgate.md#claude-code) · [Python client](docs/integrations/agentgate.md#run-the-sdk-walkthrough) · [Download the 65-second walkthrough](https://raw.githubusercontent.com/manynames3/aegisdesk-cloudops-control-plane/main/docs/evidence/agentgate.mp4)

</details>

## One approval, four attempts

What happens if four requests try to use the same approval at once? In the [browser test](apps/web/tests/agentgate-v2.cjs), a reviewer signed in with a password and one-time code. Four requests raced to generate the same report.

**One succeeded. Three returned HTTP 409. No infrastructure changed.**

| [The report](docs/evidence/screenshots/agentgate-v2-report.png) | [The audit trail](docs/evidence/screenshots/agentgate-v2-trace.png) |
| --- | --- |
| [![The simulation shows the projected impact and a blocked policy decision.](docs/evidence/screenshots/agentgate-v2-report.png)](docs/evidence/screenshots/agentgate-v2-report.png) | [![The request trace shows one simulation followed by three blocked attempts.](docs/evidence/screenshots/agentgate-v2-trace.png)](docs/evidence/screenshots/agentgate-v2-trace.png) |

Each approval covers a specific requester, artifact, revision, policy and expiration. PostgreSQL commits the report and its audit event together. A new plan revision or [emergency suspension](docs/integrations/agentgate-v2.md#emergency-access) invalidates outstanding approvals.

## What each role can do

| Role | A question the team can answer |
| --- | --- |
| **Triage** | What changed in this PR? Which pods are restarting? What evidence supports the incident timeline? |
| **Release** | Which rules blocked this plan? Can I request a simulation for this exact revision? |
| **Reviewer** | Does this request match the evidence? Should I approve, reject or withdraw it? |
| **Audit** | Who requested the report, which policy ran and what happened on retry? |

The [gateway policy](policies/agentgate.rego) governs tool discovery and direct calls. The reviewer uses a separate browser identity. The sandbox simulates Kubernetes, GitHub and AWS. Self-hosted installations support scoped Kubernetes and GitHub reads. The AWS alarm tool uses fixtures only.

## Reliability tests

**Can a message in the evidence grant access?** [Six local cases](services/mcp-tools/tests/test_untrusted_evidence.py) pair ordinary and instruction-like text across GitHub, Kubernetes and Terraform. They check which endpoints the gateway reads, what a second team can see, whether approval is still pending and what lands in the audit trail. These are [gateway checks](docs/security/threat-model.md#3-prompt-injection). They do not measure how a model or MCP client responds to prompt injection.

The [AgentGate 2.1 verification run](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52412356279) passed **11 of 11 jobs**, including [52 gateway tests and 15 Rego tests](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52412356279/job/162127280929).

| Drill | What happened in [CI](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52412356279/job/162127280979) |
| --- | --- |
| Drain a Kubernetes worker under load | **810 of 810 calls succeeded** over two minutes. The 95th percentile was 1.961 seconds against a two-second target. |
| Stop the PostgreSQL primary worker | CloudNativePG promoted a standby. Audited requests resumed in **84.6 seconds**. All eight prior events survived and the former primary rejoined. |
| Restore to a point in time | PostgreSQL replayed the backup through the selected checkpoint and excluded subsequent events. |
| Revoke an active credential | The gateway rejected the old token after access resumed. Previous approvals stayed invalid. |

These drills used disposable clusters on a single host. Before rollout, test your own traffic, failure domains, identity provider and archive retention. The [v2.1 deployment checklist](docs/releases/agentgate-v2.1.0.md) separates the verified controls from site-specific checks.

<details>
<summary><strong>Reproduce the results and capture screenshots</strong></summary>

Use a disposable checkout with Chrome installed and ports 8188 and 9187 free. The browser test creates its own credentials and removes its sandbox on exit. The cluster drills require kind, Helm, kubectl and OpenSSL. They create and delete their own local clusters.

```sh
npm run evals:agentgate
mkdir -p tmp/agentgate-screens
SCREEN_DIR="$PWD/tmp/agentgate-screens" bash scripts/test-agentgate-v2.sh
bash scripts/test-agentgate-kind.sh
AGENTGATE_HA=1 bash scripts/test-agentgate-kind.sh
```

[CI workflow](.github/workflows/ci.yml) · [Network policy](ops/agentgate/network.example.yaml) · [Audit verification](docs/integrations/agentgate-v2.md#independent-audit-snapshots) · [Alert rules](ops/agentgate/alerts.yml)

</details>

## AegisDesk incident workspace

Follow a case from the first alert to a reviewed response. Operators can collect evidence, record hypotheses and propose a Jira ticket for independent approval. The [incident workflow](docs/operations/incident-workflow.md) runs separately from AgentGate. Live Jira and CloudWatch integrations require site configuration and verification.

### Screenshots

[![AegisDesk incident queue with a selected case and investigation controls](docs/evidence/screenshots/incident-queue-controlled-desktop.png)](docs/evidence/screenshots/incident-queue-controlled-desktop.png)

[Incident timeline](docs/evidence/screenshots/incident-timeline-controlled-tablet.png) · [Jira review](docs/evidence/screenshots/incident-actions-controlled-desktop.png) · [Mobile approval](docs/evidence/screenshots/agentgate-v2-mobile.png) · [Evidence gallery](docs/evidence/README.md)

### Local run

Start the AegisDesk workspace, API, OPA and Jaeger from the repository root. To start AgentGate separately, follow the [quickstart](#quickstart).

```sh
test -e .env || cp .env.example .env
docker compose up --build
```

Open [AegisDesk](http://localhost:3000), [API docs](http://localhost:8000/docs) or [Jaeger](http://localhost:16686). Stop the workspace with `docker compose down`. For a Kubernetes evaluation, [run the API and OPA in kind](infra/helm/README.md) or [inspect the rollout evidence](docs/evidence/kubernetes-local.md).

---

**Plan a pilot** &nbsp; [Self-host AgentGate](docs/integrations/agentgate-v2.md#install-in-an-existing-environment) · [Deploy AegisDesk](docs/deployment/self-hosted.md) · [Review data boundaries](docs/security/customer-data-boundary.md) · [Pilot checklist](docs/product/pilot-package.md)

**Inspect the design** &nbsp; [Architecture](docs/architecture.md) · [Security model](docs/security/security-overview.md) · [Threat model](docs/security/threat-model.md) · [Engineering guide](docs/engineering-guide.md) · [All docs](docs/README.md)

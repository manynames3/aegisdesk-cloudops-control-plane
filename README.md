![AegisDesk with AgentGate MCP. Give agents evidence. Keep control of changes.](docs/assets/aegisdesk.svg)

<p align="center">
  <a href="#agentgate-21"><strong>Run locally</strong></a> &nbsp;·&nbsp;
  <a href="#one-approval-four-simultaneous-attempts"><strong>See the test results</strong></a> &nbsp;·&nbsp;
  <a href="docs/evidence/agentgate.mp4"><strong>Watch 65s demo</strong></a> &nbsp;·&nbsp;
  <a href="https://d27myiy7bbj1rz.cloudfront.net">AWS preview</a>
</p>

**AegisDesk** gives platform and SRE teams one place to investigate incidents, review proposed actions and trace decisions. **AgentGate MCP** lets Codex and Claude Code inspect that evidence and explain Terraform risk without receiving AWS credentials.

![AgentGate 2.0 review queue showing a blocked Terraform plan, two creates, one replacement and eleven findings](docs/evidence/screenshots/agentgate-v2.png)

## What happens when a plan is blocked?

A database replacement, public ingress and broad IAM permissions show up in a Terraform review. Your on-call engineer needs to understand the impact before anyone touches production.

| Who | What they can do in AgentGate |
| --- | --- |
| **Triage engineer** | Ask a coding agent for the change counts and the rules that fired. The agent receives a scoped summary. Raw Terraform values stay in TerraGate. |
| **Release requester** | Request a simulation of the exact review revision. A triage credential alone cannot submit it. |
| **Human reviewer** | Inspect the evidence in AegisDesk, reject the request or authorize one report. A newer revision invalidates the approval. |
| **Auditor** | Follow the request through its decisions and see denied calls, policy revisions and latency in the [audit explorer](docs/evidence/screenshots/agentgate-v2-trace.png). |

**The plan stays blocked.** Approval authorizes one impact report. AgentGate has no infrastructure write tools.

## AgentGate 2.1

**Try the whole review loop on your laptop.** One command starts the gateway, PostgreSQL, Keycloak and fictional Kubernetes, GitHub and CloudWatch endpoints. The verification command exercises all nine tools and leaves a request for you to review.

Use Python 3.12, Node 22, npm and Docker Compose on macOS or Linux. Run these commands from the repository root.

```sh
./agentgate up
./agentgate verify
```

Open [the console](http://127.0.0.1:9187/gateway) as **reviewer** with the password file printed at startup. Approve a simulation, generate one report and inspect its audit trail. Run `./agentgate connect triage` for Codex setup and `./agentgate down` to stop the sandbox.

[Connect a client and try all nine tools](docs/integrations/agentgate-v2.md#connect-an-agent) · [Self-host with Helm or Terraform](docs/integrations/agentgate-v2.md#install-in-an-existing-environment) · [Understand the limits](docs/integrations/agentgate-v2.md#verification-boundary)

## One approval, four simultaneous attempts

In the end-to-end test, a reviewer signed in through Keycloak and approved one simulation from a mobile viewport. Four requests then raced to generate the report. **One succeeded (HTTP 200). Three were blocked (HTTP 409).** The Terraform plan stayed blocked.

| One simulated report | Three blocked retries |
| --- | --- |
| [![Simulation result showing no changes applied and the Terraform policy still blocked](docs/evidence/screenshots/agentgate-v2-report.png)](docs/evidence/screenshots/agentgate-v2-report.png) | [![Request trace showing one approval, one simulation and three blocked attempts](docs/evidence/screenshots/agentgate-v2-trace.png)](docs/evidence/screenshots/agentgate-v2-trace.png) |

[Mobile review](docs/evidence/screenshots/agentgate-v2-mobile.png) · [Workspace settings](docs/evidence/screenshots/agentgate-v2-workspace.png) · [Browser assertions](apps/web/tests/agentgate-v2.cjs)

<details>
<summary>Reproduce the test and capture the screenshots</summary>

Use a disposable local checkout with the prerequisites above and Chrome installed. Stop the regular sandbox first to free ports 8188 and 9187. The integration test creates its own credentials and fictional data, adds a one-time code to the reviewer sign-in, restores a database backup and checks that an outage blocks access. It removes its containers and test database on exit.

```sh
mkdir -p tmp/agentgate-screens
SCREEN_DIR="$PWD/tmp/agentgate-screens" bash scripts/test-agentgate-v2.sh
```

The screenshots show the live local application. Request IDs, times and metrics vary by run. All AWS responses in this test come from a local simulator.

</details>

## Try AgentGate

### Lightweight SQLite walkthrough

This five-tool demo shares port 9187 with the team sandbox. Run one at a time.

Use macOS or Linux with **Python 3.12, Node.js 22, npm, Bash and curl**. First launch downloads dependencies and checks the OPA binary. The demo uses fictional data. No cloud account, AI subscription or Terraform installation is required.

From the repository root, run this command and leave it running.

```sh
npm run demo:agentgate
```

<details>
<summary>Starting from a fresh clone?</summary>

```sh
git clone https://github.com/manynames3/aegisdesk-cloudops-control-plane.git
cd aegisdesk-cloudops-control-plane
npm run demo:agentgate
```

</details>

1. Open [Approvals](http://127.0.0.1:3187) and select **reviewer.token** from the temporary folder printed in your terminal. On macOS, press **⌘⇧G** in the file picker and paste the folder path.
2. Select **review_demo**. Look for **2 creates**, **1 replacement**, **critical risk** and **11 findings**. The first request is waiting for you.
3. Choose **Approve simulation → Generate report → View request trace**. Compare the request, approval and report events. No infrastructure changes.

## Connect your coding agent to the SQLite demo

AgentGate runs on the same computer as your client. Use **Streamable HTTP** at `http://127.0.0.1:9187/mcp`. The browser at port `3187` is for human review.

| Get started | What to try |
| --- | --- |
| [Connect Codex CLI](docs/integrations/agentgate.md#codex-cli) | Ask for the change summary and policy findings for `review_demo`. |
| [Connect Claude Code](docs/integrations/agentgate.md#claude-code) | Ask what evidence is available for `INC-PAYMENTS` and what is missing. |
| [Run the included Python client](docs/integrations/agentgate.md#run-the-sdk-walkthrough) | Exercise all five tools, see two denied calls and submit a simulation using separate role credentials. |

**First prompt for either client**

> Use AgentGate to inspect `review_demo`. How many resources would be replaced? Which findings explain the risk? Cite the rule IDs and tell me what the summary cannot establish.

The triage role can read three tools. Only the release role can request a simulation. Keep `reviewer.token` out of agent workspaces and prompts. **Ctrl-C** in the launcher terminal stops the demo and deletes its temporary workspace. Restarting creates new credentials.

## Choose your evaluation

| | AgentGate MCP | AegisDesk workspace |
| --- | --- | --- |
| **Best for** | Testing what a coding agent can see and request | Walking through an incident with operators and approvers |
| **Where** | [Team sandbox](#agentgate-21) or [SQLite demo](#try-agentgate) | [AWS evaluation](https://d27myiy7bbj1rz.cloudfront.net) or [Docker Compose](#local-run) |
| **Try** | Review a blocked Terraform change and generate one simulated report | Inspect a team queue, switch reviewer roles and replay a policy decision |
| **Scope** | v2 sandbox or SQLite demo · simulation only | Evaluation personas · hosted live Jira and CloudWatch workflows remain unverified |

The AWS evaluation does **not** host AgentGate. For a self-hosted pilot, start with the [deployment guide](docs/deployment/self-hosted.md), [data boundaries](docs/security/customer-data-boundary.md) and [pilot checklist](docs/product/pilot-package.md).

## Verify the controls

[![CI](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/workflows/ci.yml/badge.svg)](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/workflows/ci.yml)
[![MIT License](https://img.shields.io/badge/license-MIT-126b68)](LICENSE)

**[New in 2.1](docs/releases/agentgate-v2.1.0.md)** · Suspend a compromised identity across replicas, verify tamper-evident audit snapshots offline and restrict gateway traffic with a default-deny network policy. The optional CloudNativePG profile adds automatic database failover. Existing PostgreSQL installations remain supported.

The [v2 workflow](.github/workflows/ci.yml) tests a Keycloak password and one-time code, concurrent approvals and a PostgreSQL restore. It also scans the runtime image and [installs two replicas in Kubernetes](docs/integrations/agentgate-v2.md#exercise-the-deployment), drains a worker under traffic and promotes a database standby. The [release boundary](docs/integrations/agentgate-v2.md#release-boundary) explains what still requires a customer pilot.

The [v2.0 verification run](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52384892218) passed all 11 jobs. It exercised **47 gateway cases** against [TerraGate](https://github.com/manynames3/terragate) evidence and **15 Rego tests**. All **300 Kubernetes calls** succeeded during the worker drain drill. A separate PostgreSQL promotion preserved all 608 prior audit events.

```sh
npm run smoke:agentgate
npm run evals:agentgate
```

Local evaluations use a bundled snapshot. [Reproduce the TerraGate exchange](docs/integrations/agentgate.md#terragate-exchange) to test the full export and import path. See [operating limits](docs/integrations/agentgate.md#operating-limits) before using the gateway beyond the demo.

<details>
<summary><strong>How the controls work</strong></summary>

- **Identity and policy.** The server maps a bearer credential to a role, team and environments. [Rego](policies/agentgate.rego) governs tool discovery and direct calls.
- **Independent review.** The [simulation workflow](services/api/app/agentgate/simulations.py) binds the requester, artifact, revision, policy and expiry. The report and its audit event commit together.
- **Operational visibility.** The [activity panel and Prometheus rules](docs/integrations/agentgate.md#operations) cover calls, throttling, latency and availability. Local administrators retain control over the SQLite file.
- **Incident response.** AegisDesk separately supports an [independent Jira approval workflow](docs/operations/incident-workflow.md). An uncertain dispatch must be reconciled before another attempt.

[Architecture](docs/architecture.md) · [Security model](docs/security/security-overview.md) · [Threat model](docs/security/threat-model.md) · [AgentGate 2.1 deployment checklist](docs/releases/agentgate-v2.1.0.md) · [1.0 release notes](docs/releases/agentgate-v1.0.0.md)

</details>

## Screenshots

[Incident workspace](docs/evidence/screenshots/incident-hosted-desktop.png) · [Controlled Jira review](docs/evidence/screenshots/incident-actions-controlled-desktop.png) · [Simulation trace](docs/evidence/screenshots/agentgate-trace.png) · [Full gallery and test conditions](docs/evidence/README.md)

## Local run

To run the **AegisDesk workspace** with its API, OPA and Jaeger, use Docker Compose from the repository root. AgentGate starts separately with [its own launcher](#try-agentgate).

```sh
test -e .env || cp .env.example .env
docker compose up --build
```

Open [AegisDesk](http://localhost:3000), [API docs](http://localhost:8000/docs) or [Jaeger](http://localhost:16686). Run `docker compose down` to stop the stack.

[Engineering guide and validation](docs/engineering-guide.md) · [Reviewer guide](docs/reviewer-guide.md) · [Known limitations](docs/support/known-limitations.md) · [Documentation index](docs/README.md)

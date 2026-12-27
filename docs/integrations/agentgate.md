# AgentGate MCP v1.0.0

AgentGate connects a real MCP client to scoped AegisDesk incident evidence, imported TerraGate findings and a human-reviewed simulation. The HTTP server is opt-in and local. It cannot apply a plan, refresh cloud logs, post a comment or approve a request. Those boundaries also apply to an administrator using an MCP credential.

[Walkthrough video](../evidence/agentgate.mp4) · [Architecture decision](../adrs/013-agentgate-mcp.md) · [Transport security](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [Snapshot schema](../../contracts/agentgate/terragate-review-v1.schema.json)

## Architecture and trust boundaries

```mermaid
flowchart LR
    SDK["Isolated SDK client<br/>One role token"] -->|Streamable HTTP| GW["AgentGate MCP<br/>127.0.0.1 · 9187"]
    UI["Reviewer browser<br/>Separate signed identity"] -->|Local API| API["Review and simulation<br/>127.0.0.1 · 8187"]
    GW --> OPA["OPA / Rego"]
    API --> OPA
    GW --> DB[("SQLite<br/>Evidence, requests, audit")]
    API --> DB
    TG["TerraGate exporter"] -->|Verified snapshot| OP["Trusted importer"]
    OP --> DB
    PROM["Local Prometheus"] -->|Metrics token| GW
```

The operator controls the host, launcher, policy files and imports. Only the reviewer API can decide a request or generate a report. The MCP listener has no cloud or message dispatch credentials. Anyone with administrator access to this machine can modify the database or read local credentials. Use fictional data in the demo.

## Run the fictional workspace

Use macOS or Linux on Arm64 or x86-64 with Python 3.12, Node 22, npm, Bash and curl. Run from the repository root. First use downloads Python dependencies, the lockfile's frontend dependencies if absent, and a checksum-pinned OPA 1.16.1 binary. No AWS, model, GitHub or Terraform credentials are required.

```sh
npm run demo:agentgate
```

1. Open [Approvals](http://127.0.0.1:3187). Select **reviewer.token** from the temporary directory printed by the launcher. On macOS, use Command-Shift-G in the file picker and paste the directory. This authenticates a local manager using an ephemeral signing key. The signing key is discarded before the servers start.
2. Inspect the revision, binding, counts and critical evidence. The source policy blocks the change. You can still approve the simulation to understand the potential impact. Only the report can be generated.
3. Select **Approve simulation**, then **Generate report**. Open **View request trace** to check which identity requested, approved and consumed it.
4. [Run the SDK walkthrough](#run-the-sdk-walkthrough) or connect [Codex](#codex-cli) or [Claude Code](#claude-code).

## Run the SDK walkthrough

For the fastest test, keep the demo running and open a second terminal in the repository root. Replace the path below with the folder printed by the launcher. Keep the quotes.

```sh
DEMO_DIR='/path/printed/by/launcher'
services/mcp-tools/.venv/gateway/bin/python scripts/agentgate-client.py "$DEMO_DIR"
```

You should see three tool lists and seven calls. Two denials are intentional. The payments triage agent cannot read `INC-PLATFORM` or request a simulation. The release worker then submits a separate simulation request. Refresh **Approvals** in the browser to see it.

The trusted launcher starts one worker per role using macOS `sandbox-exec` or a local Linux Docker daemon with host networking. The Linux worker runs without host mounts or capabilities. Other host network services remain reachable. Each worker checks that it cannot read the reviewer token, metrics token, registry, database or agent token files before accepting its one token from stdin. There is no unsandboxed fallback. Append `--role triage`, `--role release` or `--role audit` to run a single role.

## Connect a coding agent

Use a **local CLI on the same computer** as the demo. AgentGate accepts Streamable HTTP at `http://127.0.0.1:9187/mcp`. It reads one bearer credential per request. Port `3187` serves the browser and `8187` serves the human review API. A remote cloud agent cannot reach your computer through its own loopback address.

### Set up the triage credential

Keep `npm run demo:agentgate` running. In a second terminal, set the following variable **before** starting Codex or Claude Code. Replace the example directory with the one printed by the launcher.

```sh
DEMO_DIR='/path/printed/by/launcher'
export AGENTGATE_TRIAGE="$(cat "$DEMO_DIR/agents/triage.token")"
unset DEMO_DIR
```

Use this shortcut only for a trusted client with fictional data. The launcher isolates its bundled SDK workers. It cannot isolate arbitrary shells or other apps running under your account. For an untrusted client, use a separate restricted OS account on the same host and supply only the triage value through its secret manager. Never share the operator directory, the reviewer file or the metrics credential. Keep token values out of prompts, source files and shell history.

### Codex CLI

[Set up the triage credential](#set-up-the-triage-credential) first. From that same terminal, register the server once, verify the configuration and start a new Codex session.

```sh
codex mcp add agentgate --url http://127.0.0.1:9187/mcp --bearer-token-env-var AGENTGATE_TRIAGE
codex mcp get agentgate
codex
```

In Codex, enter `/mcp` and try the [sample prompts](#sample-prompts). The configuration stores the environment variable name. A GUI or a terminal that was already running may not have received the new value. [Codex MCP configuration](https://developers.openai.com/codex/mcp/)

### Claude Code

[Set up the triage credential](#set-up-the-triage-credential) first. Run this from the project where you want to use the server. Keep the single quotes around the header so your shell passes the variable reference to Claude Code.

```sh
claude mcp add --transport http --scope local agentgate http://127.0.0.1:9187/mcp --header 'Authorization: Bearer ${AGENTGATE_TRIAGE}'
claude mcp get agentgate
claude
```

Look for **Connected** in the status. Enter `/mcp` inside Claude Code to inspect the tools. [Claude Code MCP configuration](https://code.claude.com/docs/en/mcp)

### Sample prompts

> Use AgentGate's terraform_plan_summary and terraform_policy_check on review_demo. How many resources would change? Cite the rule IDs for public access and IAM risk. Which details are unavailable?

Expect two creates, one replacement and critical risk. The stored decision is blocked. Look for `SEC-SG-001` and `SEC-IAM-001`. The tools return opaque resource references. They cannot recover raw addresses or apply a plan.

> Use incident_evidence_lookup for INC-PAYMENTS. What is the severity, when was evidence checked, and how much evidence is available?

Expect a high-severity incident with unavailable evidence and zero entries. An unavailable source cannot establish that the system is healthy.

### Request a simulation and inspect the audit trail

Triage sees three tools. For the other roles, return to the **operator terminal** in the repository root and use the isolated SDK launcher.

```sh
DEMO_DIR='/path/printed/by/launcher'
PY=services/mcp-tools/.venv/gateway/bin/python
"$PY" scripts/agentgate-client.py "$DEMO_DIR" --role release
```

Refresh [Approvals](http://127.0.0.1:3187), select the pending request, then choose **Approve simulation → Generate report → View request trace**. The release worker reuses its walkthrough key, so a retry returns the same request. The demo also seeds one separate request at startup.

```sh
"$PY" scripts/agentgate-client.py "$DEMO_DIR" --role triage
"$PY" scripts/agentgate-client.py "$DEMO_DIR" --role audit
```

The audit example filters for blocked calls from the last hour. Use **Audit explorer** to see other outcomes. A simulation cannot change the Terraform policy decision.

### Reconnect or disconnect

- **Connection refused** — Check that the demo is running on this computer and the client URL ends in `/mcp` on port `9187`.
- **401 or expired session** — Restart the demo if needed. Each launch rotates all credentials. Repeat the credential setup in your client terminal and relaunch the CLI. You can keep the server registration.
- **Missing tools** — Check the [role table](#contracts). A triage credential cannot submit requests, approve them or search the audit log.
- **Disconnect** — Exit the client, run the matching removal command below and unset the variable. Stop the demo with Ctrl-C in its original terminal.

```sh
# Codex
codex mcp remove agentgate
# Claude Code, from the same project
claude mcp remove --scope local agentgate
# In each terminal where you exported the token
unset AGENTGATE_TRIAGE
```

## Contracts

| Tool | Scope and inputs | What the caller receives |
|---|---|---|
| `incident_evidence_lookup` | triage · `incident_id` e.g. `INC-PAYMENTS` | Version, severity, evidence counts and freshness, trusted runbook identifiers. Unavailable is distinct from empty and never checked. |
| `terraform_plan_summary` | triage or release · `review_id` e.g. `review_demo` | Counts, age, risk and flags based on stored checks. Replacements count once. An absent flag is not proof of safety. |
| `terraform_policy_check` | triage or release · `review_id` | Stored policy revision prefix, timestamp, decision and up to 80 rule/severity/resource triples. Truncation is explicit. No Terraform or model invocation. |
| `approval_request_create` | release · `review_id`, positive `expected_revision`, `idempotency_key` | One simulation receipt. Retrying the same input returns the existing request. Choose a new key for a separate request. |
| `audit_log_search` | audit with manager/admin · integer Unix seconds `from_utc`, `to_utc` | Team-scoped time window up to 24 hours, start inclusive. Filter by tool, outcome or request_id. Default and maximum limit 20. Supply the same filters with the returned cursor within five minutes. |

The sample audit identity belongs to payments. The `other` client belongs to platform. Every grant is restricted to dev. The registry binds opaque credentials to subject, team, client, role, environments, scope and expiry. A caller cannot provide those fields as arguments. A manager's client credential cannot authenticate to the human API.

### Decisions and evidence

```text
POST /mcp → validate bearer + envelope → typed arguments → OPA + scoped lookup
          → bounded projection → durable audit → structured response
                               ↘ pending review → independent decision → one report
```

OPA checks both discovery and direct calls. A known allow and deny must succeed on startup. The gateway also checks the policy revision before evaluation. Editing policies requires restart. Missing OPA, malformed decisions and audit failures withhold protected data. Limits per minute are 30 calls/discoveries per subject and client, 120 per team, five submissions per subject, and 600 HTTP requests across the listener. The server caps concurrency at 32, input at 16 KiB and normal structured output below 28,000 encoded bytes to allow for a text copy. The demo uses a 500 ms OPA subprocess timeout and a five-second HTTP deadline. A dropped response never proves the request failed. Retry with the original idempotency key.

The API registers the following routes only when `AGENTGATE_REVIEW_ENABLED=1` and public persona issuance is disabled. Reviewers need an explicit team, subject and environment entry in `AGENTGATE_REVIEW_GRANTS`, for example `{"payments":{"local-reviewer":["dev"]}}`. Missing grants deny access. Restart the reviewer API after editing grants. The queue, trace, dashboard and decisions use those grants and OPA. Authorized managers and admins can read up to 50 requests ordered by expiry or one exact request, decide with `{version, action}` where action is approve or reject, and generate a simulated report with `{version}`.

```text
GET  /agentgate/requests
GET  /agentgate/requests/{id}
POST /agentgate/requests/{id}/decision
POST /agentgate/requests/{id}/simulate
POST /agentgate/trace
GET  /agentgate/health
```

Requesters cannot review their own submissions. The binding covers action, renderer version, request, principal, expiry, policy, review revision, artifact digest and normalized evidence. Approval expires within 15 minutes or sooner if the grant or snapshot expires. Superseding a review invalidates pending and approved requests. Changing the policy or losing requester authorization prevents use. Report generation rechecks eligibility and saves its conditional state change, report and audit event in one SQLite transaction. A 409 requires a fresh read. A simulated report is never a transferable approval for a future apply.

## TerraGate exchange

Use the exporter in TerraGate's own Python environment. The application does not need a second installation or database to run the seeded demo. For the full integration check, point TG at a clean checkout of [the tested TerraGate revision](https://github.com/manynames3/terragate/tree/b5f7d8d023e48293f6c01f47518f83bf3cd81ee4).

```sh
TG=/path/to/pinned/terragate
python3.12 -m venv tmp/tg-env
tmp/tg-env/bin/python -m pip install -r "$TG/apps/api/requirements.txt"
tmp/tg-env/bin/python evals/agentgate/terragate.py "$TG"
AGENTGATE_INTEGRATION=tmp/terragate-eval/risk.json npm run evals:agentgate
```

The suite exercises a safe plan, broad S3 ACL with missing tags, public SSH with wildcard IAM and a database replacement, then reverse-order replacement with unknown encryption. It uses TerraGate's actual API and local storage in a temporary directory. The exporter verifies the artifact within TerraGate. Only normalized counts, decisions, opaque references, rule IDs, severities and provenance leave the exporter.

For a private review, configure TerraGate's verified Cognito identity and active membership, set TERRAGATE_ACCESS_TOKEN in the operator environment, and use `scripts/export-terragate.py --run RUN --organization ORG --revision 1 --output review.json` with TerraGate's API on PYTHONPATH. Private Cognito integration has not been live-tested. The organization must match. Public-demo mode is rejected. Transfer the expected SHA-256 through a trusted channel. The digest checks integrity and cannot authenticate an untrusted sender.

Import from the **AegisDesk** environment outside MCP. Use the intended SQLite file, OPA path and a trusted configuration such as `AGENTGATE_ORGS='{"example":"payments"}'`. Invoke `python -m app.agentgate.snapshots review.json --sha256 DIGEST` with `PYTHONPATH=services/api`, `AEGISDESK_DB_PATH`, `AEGISDESK_POLICY_MODE=opa_subprocess`, `AEGISDESK_OPA_EXECUTABLE` and `AEGISDESK_OPA_POLICY_PATH` set. Do not import private records into the disposable demo. Snapshots are point-in-time evidence. The gateway cannot observe later upstream changes until another import. The importer rejects unrecognized schemas, unknown fields, foreign mappings, future timestamps, revision conflicts and rollback. Unknown values and snapshots older than 24 hours block simulation.

## Operations

Open **Audit explorer** for the last 15 minutes of completed tool calls across the reviewer's visible scope. The chart updates every 15 seconds, independently of the request ID search. Alerts flag gateway failures, three or more throttled calls or a peak latency of two seconds or more. A failed refresh clears the counters. Events denied before a resource is identified carry team-level context only.

![Review trace and activity panel](../evidence/screenshots/agentgate-trace.png)

For optional local scraping, use a trusted Prometheus process with its own credential. Keep the demo running. With `DEMO_DIR` set as above, run the following in a separate terminal from the repository root.

```sh
cp ops/agentgate/{prometheus,alerts}.yml "$DEMO_DIR/"
prometheus --config.file="$DEMO_DIR/prometheus.yml" --storage.tsdb.path="$DEMO_DIR/metrics-data" --web.listen-address=127.0.0.1:9090
```

The loopback endpoint `GET /metrics` requires the separate bearer in `metrics.token`. For a standalone listener configure `AGENTGATE_METRICS_DIGEST` with the lowercase SHA-256 hex of the exact bearer. Scrapes cover the process across all teams. The exporter includes readiness, aggregate rejects, tool counters and latency histograms in seconds. Only tool and outcome labels are exported. Use the [alert rules](../../ops/agentgate/alerts.yml) to inspect unavailability, errors and throttling in Prometheus. Configure delivery separately if needed. Stop Prometheus before exiting the demo.

## Operating limits

- The queue displays 50 requests ordered by expiry. An older pending request can fall out of view. The human API can still retrieve it by exact ID while the workspace exists.
- Readiness checks cover OPA and storage. A missing or malformed credential registry can return 401 while readiness remains green. For a persistent listener, check registry permissions and syntax and replace the file atomically.
- Restarting the demo clears all records. A credential renewal that changes the requester grant can invalidate a pending review. Retries can have separate audit IDs even when the receipt is unchanged.
- Treat the host and its administrators as trusted. The gateway has no hosted endpoint. See [ADR 013](../adrs/013-agentgate-mcp.md) for the deployment boundary.

## Verification and recovery

- The launcher checks Python and pip before use. It preserves a broken virtual environment under `services/mcp-tools/.venv/gateway.incomplete-*` and builds a replacement. If creation fails, set `AGENTGATE_PYTHON` to a Python 3.12 executable with venv and ensurepip support. A checksum mismatch stops startup. Verify the source before replacing a corrupted OPA download.

- `npm run smoke:agentgate` launches temporary HTTP listeners with real SDK clients. `npm run evals:agentgate` includes Rego tests, races, failure injection and synthetic data across responses, audit storage, logs and spans.
- The [CI job](../../.github/workflows/ci.yml) also runs the pinned TerraGate suite and a Chrome smoke test. It publishes only `results.json` and `summary.md` from `tmp/agentgate-results`. Check the revision, policy hash and source mode before interpreting results.
- For a browser check on a running demo with Chrome installed, run `node apps/web/tests/agentgate-smoke.cjs "$DEMO_DIR"` against a fresh pending request. This consumes one simulation. The script checks desktop, mobile width, keyboard approval and trace navigation.
- Audit events use dedicated tables outside general AegisDesk replay/export. Store pseudonymous identifiers, outcome codes, time, policy revision and correlation data. The application only appends events. Database administrators can alter them. Disposable data is removed when the launcher exits. Standalone SQLite files require operator-managed retention.
- The listener emits structured logs and OpenTelemetry spans. A separately launched listener can export traces with OTEL_EXPORTER_OTLP_ENDPOINT. The demo launcher intentionally strips inherited environment credentials and exporters.
- Press Ctrl-C to stop the demo and delete the temporary directory. A fresh launch generates new keys and fictional data. For a persistent local setup, stop the listener, revoke registry credentials and disable the review routes. Preserve the database for investigation. Existing stdio smoke and incident workflows remain independent.
- There is no hosted AgentGate deployment. Remote use needs audience-bound OAuth access tokens, restricted network and filesystem access, durable transaction parity and separate operational validation. Existing DynamoDB support for AegisDesk does not enable AgentGate on DynamoDB.

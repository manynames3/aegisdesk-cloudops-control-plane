# AgentGate MCP 2.0 · Sandbox and self-hosted pilot

AgentGate serves nine typed tools from one Streamable HTTP endpoint. A reviewer uses a separate browser client. Only a human can authorize or consume a simulated report. The gateway never applies Terraform, restarts pods, comments on PRs or calls AWS.

## Run a disposable team

Use a local Docker engine with Compose v2 or newer, Python 3.12, Node 22 and npm on macOS or Linux. Leave ports 8188 and 9187 free. Stop the SQLite walkthrough first. The first build downloads packages and images. No cloud account is needed.

```sh
./agentgate up
./agentgate doctor
./agentgate verify
```

Open [the reviewer console](http://127.0.0.1:9187/gateway). Sign in as **reviewer** with the password from the file printed by the launcher. Read the file locally and keep it out of prompts and logs. Select the pending request for **review_demo**. Approve it, generate one report and follow **View request trace**. The plan stays blocked. To try withdrawal, run verification again after a minute and withdraw the new approval before generating a report.

- `up` generates sandbox secrets once under a private directory outside the repo. Locate it with `./agentgate home`. Keycloak runs in development mode and imports a fresh realm on startup. Reconnect clients after restarting.
- `verify` submits real requests to the local gateway. It leaves a pending example and tests one simulated report with four competing consumers. Its 20 sequential timing samples exclude AI inference. Repeated runs can trigger the five submissions per minute cap.
- `status` shows services. `logs` shows recent startup diagnostics. `doctor` checks identity keys, database, policy and configured credential presence. It does not prove upstream availability.
- `./agentgate down` stops this checkout's services and keeps PostgreSQL data. To delete the sandbox database, use `./agentgate down --remove-sandbox-data`. Local credentials remain under the private workspace directory. Delete that directory only after discarding the matching database.
- This sandbox demonstrates role boundaries over HTTP. Anyone controlling the same OS account or Docker can read all sandbox credentials. Never run untrusted local agents as the operator. For isolated SDK workers use the [SQLite walkthrough](agentgate.md#run-the-sdk-walkthrough).

## Connect an agent

In a shell that can read only its assigned credential in a real deployment, provide an access token via the client's secret environment. For a trusted sandbox demonstration, run these commands from the checkout.

```sh
export AGENTGATE_TOKEN="$(./agentgate token triage)"
codex mcp add agentgate --url http://127.0.0.1:9187/mcp --bearer-token-env-var AGENTGATE_TOKEN
codex mcp list
```

Start Codex in that shell. Sandbox tokens last 15 minutes. To renew, repeat the export and restart the client. Register the server once. `./agentgate connect release` or `./agentgate connect audit` prints role-specific instructions. Other HTTP clients can send `Authorization: Bearer <access token>` to the same URL. Keep the reviewer password and application secrets out of client configuration. Dynamic client registration and automatic client token refresh are outside this release.

| Ask the agent | Tool and example arguments | Role |
| --- | --- | --- |
| How many resources change? | `terraform_plan_summary {"review_id":"review_demo"}` | triage, release |
| Why did policy block this plan? | `terraform_policy_check {"review_id":"review_demo"}` | triage, release |
| Is there fresh incident evidence? | `incident_evidence_lookup {"incident_id":"INC-PAYMENTS"}` | triage |
| Which checks are missing? | `k8s_workload_health {"source":"kubernetes"}` | triage |
| Show warning times and current rollout revisions | `k8s_incident_timeline {"source":"kubernetes"}` | triage |
| Count infrastructure and sensitive paths | `github_pr_risk_summary {"source":"github","number":1}` | triage |
| How many alarms are firing in the fixture? | `aws_alarm_summary {"source":"aws"}` | triage |
| Request a single report for revision 1 | `approval_request_create {"review_id":"review_demo","expected_revision":1,"idempotency_key":"review-1"}` | release |
| Follow a request across retries | `audit_log_search` with Unix seconds `from_utc`, `to_utc`, optional `request_id` and `cursor` | audit |

Each GitHub count covers at most the first 100 files. A test-like filename is a heuristic. Kubernetes reads up to 100 entries per collection, orders the returned events and shows up to 30. Current deployment revisions are not a full rollout history. Treat a truncated response as partial evidence. AWS only accepts local fixture endpoints and no token. Disabled connectors are omitted from discovery.

## Install in an existing environment

The deployable unit includes MCP, the reviewer page, local OPA and the review API. It requires existing PostgreSQL, a Keycloak-compatible provider, TLS termination and secret management. The chart creates a Deployment and ClusterIP Service only. No cloud resources, public endpoint or database are provisioned.

1. Run `./agentgate build`. Scan and publish the resulting `agentgate-local:2` through your approved image pipeline. Use an immutable digest in a deployment. Build for the cluster architecture.
2. Adapt [the example settings](../../ops/agentgate/self-hosted.example.json). Replace every subject with the actual OIDC subject. Use separate clients for services and reviewers. Only service clients use client credentials. Configure the public reviewer client for authorization code with S256 PKCE, the exact redirect URI `https://gateway.example.test/gateway` and the gateway origin as its allowed web origin.
3. Issue short-lived RS256 access tokens with issuer, subject, authorized party (`azp`), `iat`, `exp`, `typ=Bearer` and one audience. Set that audience to the gateway URL ending in `/mcp` for tools and to `agentgate-review` for the reviewer. Keys refresh after 60 seconds. Use a stable subject per person. Require MFA for reviewers at the identity provider. Closing the console clears local state, while the provider may retain SSO.
4. In an existing namespace, provision a Kubernetes Secret through the organization's secret manager. It must contain `AGENTGATE_CONFIG_JSON` with the settings JSON, `AGENTGATE_DATABASE_URL` with a dedicated PostgreSQL connection string using `sslmode=verify-full` and a trusted CA, plus only the named source credentials. Use `sslrootcert=system` for a publicly trusted database certificate. The database user needs DDL rights in its own schema during startup migrations. Keep this database separate from AegisDesk.
5. Omit unused sources. Scope GitHub to pull-request read access for the selected repository. Scope Kubernetes to list pods, events and deployments in the selected namespace. Use publicly trusted HTTPS endpoints or provide the trust chain in a controlled image. Restrict egress to those destinations, the IdP and database. Never pass original caller credentials upstream.
6. Render the chart and review it with the platform owner. The example assumes an existing Secret named `agentgate-settings`. Alternatively use the [Terraform module](../../infra/agentgate/main.tf) with an existing configured Helm provider. Supply only the secret name to Terraform.

```sh
helm template agentgate infra/helm/agentgate --namespace agentgate \
  --set origin=https://gateway.example.test --set existingSecret=agentgate-settings \
  --set-string image="$APPROVED_IMAGE"
```

Use the same arguments with `helm upgrade --install --atomic` for an authorized deployment. Route the whole host to the service on port 9187 and preserve Host and Origin. Limit incoming bodies and per-source rates at ingress. Keep health and metrics private. Suppress access logging for OAuth callback query strings and all authorization headers. Apply configuration changes by restarting every replica.

## Evidence and operations

- Run [TerraGate export](agentgate.md#terragate-exchange) in a trusted job. Set `AGENTGATE_ORGS` to a JSON map of source organizations to teams and run `python -m app.agentgate.snapshots review.json --sha256 "$EXPECTED_DIGEST"` with the gateway environment. Obtain the digest from a trusted channel. Use the sanitized review artifact only. A new revision invalidates pending and approved requests. Unknowns and stale plans block new requests.
- Import a scoped incident summary over stdin in an operator job. Only known runbook IDs are returned. Versions increase monotonically and environments cannot change.

```sh
python -m app.agentgate.ops import-incident --team shop <<'JSON'
{"incident_id":"INC-1","environment":"dev","severity":"high","version":1,"state":"never_checked","checked_at":null,"entry_count":0,"runbooks":[]}
JSON
```

- A reviewer can approve, reject, withdraw or generate one report. Active requests appear first, ordered by expiration. Pages contain 50 rows. Refresh after concurrent changes. Requests bind the exact artifact, policy revision, requester, team, environment and expiration. Renewing a credential with identical permissions preserves the original deadline. Removing a grant requires rolling out the new settings. Disabling a client at the IdP alone does not revoke already issued JWTs immediately.
- `GET /readyz` checks the database, signing keys and positive and negative Rego probes. `GET /metrics` requires a separate bearer token whose lowercase SHA-256 hex digest is in `AGENTGATE_METRICS_DIGEST`. Configure `OTEL_EXPORTER_OTLP_ENDPOINT` with the full HTTP traces endpoint. See [alert rules](../../ops/agentgate/alerts.yml). Keep metrics labels bounded and tokens out of telemetry.
- Tool budgets and approvals share PostgreSQL across replicas. HTTP overload counters and key caches are process-local. Use an ingress limit as well. Database connections open per transaction. Capacity-test realistic traffic before scaling. The production profile has no automatic connection pool or transparent credential rotation.
- Schedule `python -m app.agentgate.ops prune` to remove expired cursors and audit events and retry links beyond the configured window. Decisions, snapshots and incidents have separate lifecycles and remain stored. Restrict operator access, archive audit data independently and verify backups. A database owner can modify records. This is not immutable storage.
- Before upgrades, take a consistent backup. Restore into a separate database, run doctor and validate sample traces before switching traffic. If rollback is necessary, restore the previous image and its compatible database together. Never copy SQLite demo credentials into the shared environment.

## Verification boundary

Run `npm run evals:agentgate` for SDK, authorization and fixture regressions. The shared CI job boots a clean Compose project, runs OAuth and browser checks, races four consumers, verifies a PostgreSQL restore, stops the database to check readiness and removes the sandbox. Helm rendering and Terraform tests are offline deployment checks. Live customer identity, private certificates, real GitHub and Kubernetes permissions, high availability and site-specific load require a pilot in the target environment. AWS is excluded.

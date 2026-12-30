# AgentGate MCP 2.1 · Sandbox and self-hosted pilot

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
- `verify` submits real requests to the local gateway. It leaves a pending example. Only the isolated CI harness runs the four-consumer race. Its 20 sequential timing samples exclude AI inference. Repeated runs can trigger the five submissions per minute cap.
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

The deployable unit includes MCP, the reviewer page, local OPA and the review API. It requires existing PostgreSQL, a Keycloak-compatible provider, TLS termination and secret management. The chart creates a Deployment with at least two replicas, a PodDisruptionBudget and a ClusterIP Service. Place replicas on multiple nodes in a real deployment. No cloud resources, public endpoint or database are provisioned.

1. Run `./agentgate build`. Scan and publish the resulting `agentgate-local:2` through your approved image pipeline. Use an immutable digest in a deployment. Build for the cluster architecture.
2. Adapt [the example settings](../../ops/agentgate/self-hosted.example.json). Replace every subject with the actual OIDC subject. Use separate clients for services and reviewers. Only service clients use client credentials. Configure the public reviewer client for authorization code with S256 PKCE, the exact redirect URI `https://gateway.example.test/gateway` and the gateway origin as its allowed web origin.
3. Issue short-lived RS256 access tokens with issuer, subject, authorized party (`azp`), `iat`, `exp`, `typ=Bearer` and one audience. Set that audience to the gateway URL ending in `/mcp` for tools and to `agentgate-review` for the reviewer. Keys refresh after 60 seconds. Use a stable subject per person. Configure MFA for reviewers at the identity provider and map that assurance to the exact access token acr value in reviewer_acr. The default example requires the string 2. Tokens missing that value are rejected. Never use a hardcoded assurance mapper. Set max_token_seconds to the shortest practical lifetime, 900 by default. Closing the console clears local state, while the provider may retain SSO.
4. In an existing namespace, provision a Kubernetes Secret through the organization's secret manager. It must contain `AGENTGATE_CONFIG_JSON` with the settings JSON, `AGENTGATE_DATABASE_URL` with a dedicated PostgreSQL connection string using `sslmode=verify-full` and a trusted CA, plus only the named source credentials. Use `sslrootcert=system` for a publicly trusted database certificate. Use a dedicated database. Complete the [schema and role setup](#database-and-identity-boundaries) before installation. Application replicas validate the schema and runtime grants without running migrations.
5. Omit unused sources. Scope GitHub to pull-request read access for the selected repository. Scope Kubernetes to list pods, events and deployments in the selected namespace. For a private CA, set private_ca on the identity or source and pass an existing ConfigMap name as trustConfigMap with the PEM bundle in ca.crt. Set the PostgreSQL sslrootcert path to /var/run/agentgate/trust/ca.crt when appropriate. Restrict egress to those destinations, the IdP and database. Never pass original caller credentials upstream.
6. Use a CNI that enforces [NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/). The chart allows no ingress or egress by default. Copy [network.example.yaml](../../ops/agentgate/network.example.yaml) to network.site.yaml. Replace the example IdP IP, specify trusted ingress and monitoring pods, and restrict DNS, database, identity, telemetry and connector destinations to the required ports. Allow the API server only for in-cluster reads. Verify whether the CNI sees service or translated endpoint addresses. Review other policies selecting these pods since allows are additive. Keep labels and namespaces under platform control. For Terraform supply `network_policy_yaml = yamlencode(yamldecode(file("network.site.yaml")).network)`.
7. Render the chart and review it with the platform owner. The example assumes an existing Secret named `agentgate-settings`. Alternatively use the [Terraform module](../../infra/agentgate/main.tf) with an existing configured Helm provider. Supply only the secret name to Terraform.

```sh
helm template agentgate infra/helm/agentgate --namespace agentgate -f network.site.yaml \
  --set origin=https://gateway.example.test --set existingSecret=agentgate-settings \
  --set-string image="$APPROVED_IMAGE"
```

Use the same arguments with `helm upgrade --install --atomic` for an authorized deployment. Route the whole host to the service on port 9187 and preserve Host and Origin. Limit incoming bodies and per-source rates at ingress. Keep health and metrics private. Suppress access logging for OAuth callback query strings and all authorization headers. Apply configuration changes by restarting every replica.

## Database and identity boundaries

Run `python -m app.agentgate.ops migrate` from the image as a one-shot migration job. Supply the same self-hosted settings and CA bundle, with a separate owner connection string. Configure the database search path consistently. Only that owner needs DDL rights. Never mount the owner's secret into the Deployment.

Create a separate login for the gateway and restrict it to the following privileges. The example assumes a dedicated database named agentgate and an existing role named app_ag. Run the grants as the table owner.

```sql
GRANT CONNECT ON DATABASE agentgate TO app_ag;
GRANT USAGE ON SCHEMA public TO app_ag;
GRANT SELECT ON ag_access, ag_schema, ag_events, ag_retries, ag_requests, ag_cursors,
  ag_budget, ag_reviews, ag_incidents TO app_ag;
GRANT INSERT ON ag_events, ag_retries, ag_requests, ag_cursors, ag_budget TO app_ag;
GRANT UPDATE ON ag_requests, ag_budget TO app_ag;
GRANT DELETE ON ag_cursors, ag_budget TO app_ag;
```

The self-hosted listener checks effective grants at startup and on each readiness probe. Use the table-level grants above. Remove schema creation rights from the runtime login, including inherited grants and grants to PUBLIC. The runtime role must not own the tables. A missing audit insert privilege, extra delete rights on audit events or an update grant on an evidence column makes the pod unready. Correct the grants and check readiness again. Run doctor with the runtime credential. Migration, import and retention jobs use their own credentials and do not run the listener's role check. All self-hosted sessions require actual TLS, including migrations. A local socket will fail this check.

Use separate operator identities for retention and imports. Retention needs delete privileges on ag_events, ag_retries and ag_cursors. Imports need write privileges on their specific evidence tables and access to invalidate requests and append audit events. Protect backups and the signing infrastructure separately.

To use a short-lived Kubernetes credential, pass the name of a pre-provisioned service account as `workloadServiceAccount`. Set the source's `in_cluster` to true, omit token_env and use `https://kubernetes.default.svc`. The chart projects a token and cluster CA only when configured. The gateway rereads the token per request. Bind only the list verb for pods, events and deployments in the target namespace. The [kind acceptance test](../../evals/agentgate/cluster.py) creates this role and checks that it cannot read secrets.

Other authenticated sources use dedicated environment variables ending in `_TOKEN`. Keep one credential per team, environment and upstream target. For a public GitHub repository, omit token_env and explicitly set public_repository to true with endpoint `https://api.github.com`. Anonymous GitHub limits apply.

## Optional automatic failover

Keep an existing highly available PostgreSQL service or install the optional [CloudNativePG profile](../../ops/agentgate/ha/cluster.yaml) in an approved namespace. It requires a compatible operator (tested with 1.31.0), three schedulable zones, and a default StorageClass with appropriate volume placement. Applying it provisions three volumes and can incur charges. Review [synchronous replication and quorum](https://cloudnative-pg.io/docs/devel/replication/) with the database owner. Loss of quorum can stop writes, including audit inserts.

Wait for three ready instances. Use `gate-db-rw.<namespace>.svc` with verify-full, the public CA from gate-db-ca, and database agentgate. Use owner_ag only to migrate and grant permissions. Provision the runtime login separately. Pin supported image digests and configure continuous off-cluster backups, retention and monitoring before accepting real data. The Helm chart creates neither the operator nor the database.

## Emergency access

Run the following from a restricted operator job with separate settings and a named PostgreSQL login. Grant CONNECT and schema USAGE, SELECT on ag_schema, ag_access and ag_requests, INSERT and UPDATE on ag_access, UPDATE on ag_requests and INSERT on ag_events. Keep this credential out of listeners and agents.

```sh
python -m app.agentgate.ops suspend --team "$TEAM" --subject "$OIDC_SUBJECT"
# Disable the compromised client or user, revoke sessions and rotate credentials at the issuer.
# Verify old credentials no longer work before resuming.
python -m app.agentgate.ops resume --team "$TEAM" --subject "$OIDC_SUBJECT"
```

Suspend the configured team and subject before removing a grant. This covers all clients for that pair. New authenticated requests check PostgreSQL. Reads already in flight may finish. Creation and review recheck under the team lock. Pending requests and approvals bound to the suspended requester or approving reviewer stay invalidated. Both operator actions are audited. Synchronize clocks and issue fresh tokens strictly after the resumption second. Roll all replicas when rotating environment secrets.

## Independent audit snapshots

Schedule the [example archive CronJob](../../ops/agentgate/archive.example.yaml) in an operator namespace with a dedicated read-only login. Grant CONNECT, schema USAGE and SELECT on ag_schema and ag_events only. Supply the gateway settings and verified TLS DSN via agentgate-archive-reader. Use a separate secret containing 32 random binary bytes in key, plus an operator-only POSIX volume supporting exclusive hard links. Never mount either into a gateway. The job streams the full retained event set, publishes a new file without overwriting and verifies its HMAC-SHA256 receipt.

Forward the filename and receipt from stdout to independently retained logs. Copy snapshots to retention-locked storage, alert on gaps or failed jobs, and verify before pruning. Keep old keys in approved custody for the lifetime of their receipts. To verify offline, use the original receipt and key.

```sh
python -m app.agentgate.archive verify "$FILE" --key-file /sign/key --receipt "$RECEIPT"
```

An archive authenticates the bytes collected. It cannot establish that a database owner preserved every record before capture. A writable volume alone cannot enforce retention. Protect the receipt and archive inventory against deletion and replacement.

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
- Tool budgets and approvals share PostgreSQL across replicas. Bearer verification first reserves two shared fixed-minute budgets in PostgreSQL, http_per_minute (1,200) and peer_per_minute (600). Peers are hashed direct transport IPs. Forwarded headers are ignored. Multiple clients behind one ingress may share the same budget. The listener also limits local work before database access. The MCP listener and reviewer API each allow up to 660 verification attempts per fixed minute. At most eight unfamiliar credentials enter verification concurrently. Each failed first verification consumes one of 60 slots for that minute. On saturation a new login may receive HTTP 429 until the next window. A fingerprint seen successfully in the window can still enter verification, but the token is always checked again. Apply per-source limits at ingress as well. Each server process uses a bounded PostgreSQL pool with one warm connection, eight maximum by default, 32 waiters and a two-second acquisition timeout. Size pool_size against the total replica count plus rolling surge, migrations and operator connections. Use a writable, highly available PostgreSQL endpoint. Rotate static environment secrets by rolling the Deployment.
- Schedule `python -m app.agentgate.ops prune` to remove expired cursors and audit events and retry links beyond the configured window. Decisions, snapshots and incidents have separate lifecycles and remain stored. Restrict operator access, archive audit data independently and verify backups. A database owner can modify records. This is not immutable storage.
- Before upgrades, take a consistent backup. Restore into a separate database, run doctor and validate sample traces before switching traffic. If rollback is necessary, restore the previous image and its compatible database together. Never copy SQLite demo credentials into the shared environment.

## Verification boundary

Run `npm run evals:agentgate` for SDK, authorization and fixture regressions. The shared CI job boots a clean Compose project, requires a real password and time-based one-time code through Keycloak in the browser, checks the reviewer assurance level, races four consumers, verifies a PostgreSQL restore, stops the database to check readiness and removes the sandbox. The workflow scans the final runtime image with Trivy, rejects high and critical findings and exports a CycloneDX inventory. Run `bash scripts/lock-agentgate.sh` with uv when updating dependency pins and rebuild both architectures before publishing. The container build installs only hashed wheels.

### Exercise the deployment

Run the following on a disposable local Docker engine with kind, Helm, kubectl, OpenSSL, Node and Python. The script creates a unique cluster and kubeconfig and deletes them on exit. Optionally set AGENTGATE_PUBLIC_PR=3 to exercise a read-only public GitHub request. Leave it unset for fixture-only repositories.

```sh
./agentgate build
bash scripts/test-agentgate-kind.sh
AGENTGATE_HA=1 bash scripts/test-agentgate-kind.sh
```

The test installs the chart with a private CA, TLS Keycloak, dedicated PostgreSQL logins, two gateway replicas and a namespace-scoped reader. It verifies that missing and excessive database privileges cause HTTP 503 and that restoring the grants recovers HTTP 200. It verifies placement on two workers with different zone labels. Both runs probe allowed and denied network paths, exhaust shared verification budgets across replicas and verify a sealed export with an isolated login.

The standard run schedules six calls per second for 120 seconds, increasing to twelve per second for 15 seconds during a worker drain. It requires 810 successful calls, p95 below two seconds and all calls below five seconds. It checks rescheduling, a Helm upgrade and rollback, and a verified physical backup plus WAL replay to a named restore point. A separate manual standby promotion must preserve acknowledged events and resume requests in under 60 seconds.

The optional run installs a checksum-pinned operator in disposable kind. It stops the worker hosting the primary and requires an automatic writer change, successful audited requests within 180 seconds, preservation of prior event IDs and two streaming standbys after the worker returns. Requests may fail during promotion. Both drills use disposable storage.

### Release boundary

Use the [deployment checklist](../releases/agentgate-v2.1.0.md) to record site-specific evidence before rollout.

The kind nodes share one host. Zone labels test scheduling only. The browser test uses a disposable Keycloak realm with a generated OTP seed. The regular local sandbox uses a password alone. Before a production rollout, validate the customer's actual MFA mapping, private repository scopes, network controls, backup and failover runbooks, and peak traffic on the target topology. Obtain an independent security review of that environment. No AWS account or infrastructure write permission is required for these local checks.

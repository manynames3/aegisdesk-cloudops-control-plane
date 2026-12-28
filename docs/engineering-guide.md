# AegisDesk engineering guide

[Return to AegisDesk](../README.md) · [Run AgentGate MCP](integrations/agentgate.md)

This guide covers the AegisDesk workspace, its AWS deployment and validation commands. The local AgentGate demo has a separate launcher.

## Tech Stack

| Area | Implementation |
| --- | --- |
| Frontend | Next.js, TypeScript, Playwright, static AWS export |
| API | Python, FastAPI, Pydantic, Mangum on Lambda |
| Identity and policy | Cognito Hosted UI, PKCE, JWKS, OPA/Rego |
| State | DynamoDB hosted, SQLite local, versioned incident snapshots |
| AI and cost | Bedrock Nova Lite, deterministic fallback, AWS Cost Explorer cache |
| Integrations | In-process CloudWatch/Jira/ServiceNow adapters, local AgentGate HTTP server and separate stdio preview |
| Infrastructure and delivery | Terraform, S3/CloudFront, API Gateway, GitHub Actions/OIDC, Docker Compose |
| Observability | Structured CloudWatch logs, OpenTelemetry instrumentation, local Jaeger |

## Evidence Matrix

| Area | Evidence |
| --- | --- |
| IaC | [Terraform](../infra/terraform/main.tf), fmt/validate in CI, [verified plan/apply](evidence/live-operations.md) |
| CI/CD | [CI](../.github/workflows/ci.yml), [manual-gated AWS deployment](../.github/workflows/deploy-aws.yml) |
| Security | [Runtime IAM](../infra/terraform/main.tf), [Cognito/JWKS](../services/api/app/auth.py), [Rego policies](../policies), [data boundary](security/customer-data-boundary.md), secret scan |
| Reliability | [Versioned dispatch and reconciliation](../services/api/app/incidents.py), [failure/recovery procedures](operations/incident-workflow.md) |
| Observability | [Local trace capture](evidence/trace-sample.md), [real historical Lambda logs](evidence/live-operations.md). Hosted trace export/alerts remain gaps |
| Cost | Serverless idle profile, quotas/cache/kill switch, [cost drivers](deployment/self-hosted.md#expected-cost). Budget is not a spending cap |
| Operations | [Runbooks](operations/README.md), [troubleshooting](support/troubleshooting.md), [cleanup](deployment/self-hosted.md#teardown) |
| Testing | [API tests](../services/api/tests), [browser tests](../apps/web/tests), [policy tests](../policies), [controlled load smoke](evidence/load-smoke.md), MCP/container/infra checks |
| Documentation | [C4](architecture.md), [ADRs](adrs/README.md), [tradeoffs](architecture/tradeoffs.md), [technical evidence](evidence/technical-review.md) |

See [the earlier local verification record](evidence/technical-review.md) for test conditions and [the AgentGate candidate CI run](https://github.com/manynames3/aegisdesk-cloudops-control-plane/actions/runs/52128305015) for integration results. Hosted verification has a [separate record](evidence/live-operations.md).

## Architecture

The browser loads a static Next.js export from CloudFront/private S3 and calls FastAPI through API Gateway/Lambda. The API verifies identity, evaluates packaged OPA policy, redacts data, and uses in-process adapters and DynamoDB state. Bedrock and Cost Explorer are optional routes. CloudWatch/Jira require operator configuration. The AgentGate and stdio endpoints run locally and are excluded from this deployment.

See the [C4 context/container diagrams, runtime and auth flows, AWS boundaries, and CI/CD shape](architecture.md). [ADR-012](adrs/012-persistent-incident-actions.md) explains the action gate. [Tradeoffs](architecture/tradeoffs.md) explain Lambda, DynamoDB, Cognito, and OPA.

## Local Run

Run these commands from the repository root with Docker Compose installed.

```bash
test -e .env || cp .env.example .env
docker compose up --build
```

Open `http://localhost:3000`. API docs are at `http://localhost:8000/docs` and Jaeger at `http://localhost:16686`. Compose explicitly supplies evaluation defaults. Changing `.env` alone does not override its service environment.

To run the API and frontend directly, open two terminals at the repository root.

```bash
cd services/api
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

```bash
npm --prefix apps/web ci
npm run dev:web
```

The direct API's default `auto` policy mode selects OPA when available/configured, otherwise Python policy fallback. Compose uses HTTP OPA. See [self-hosted setup](deployment/self-hosted.md) for identity, policy, model, integration, and persistence settings.

## Validation

Run these checks from the repository root after installing local dependencies, OPA and Terraform.

```bash
npm run test:api
npm run build:web
npm run test:e2e
npm run evals
npm run smoke:load
services/api/.venv/bin/python scripts/smoke-trace.py
npm run smoke:mcp
npm run security:scan
opa test policies
terraform -chdir=infra/terraform init -backend=false
npm run validate:infra
terraform -chdir=infra/terraform test
git diff --check
```

CI also builds the API, web and MCP images. Browser tests use a loopback Jira fixture. [Run DynamoDB Local](operations/incident-workflow.md#verification-and-remaining-scope) to include storage integration tests. Without `TEST_DYNAMODB_PORT` they skip.

## Deployment And Identity

[Terraform](../infra/terraform) provisions the AWS stack. The manual [deployment workflow](../.github/workflows/deploy-aws.yml) uses OIDC, requires passing CI for the current `main` commit before apply and rejects plans with deletions. Review the plan and cost impact before dispatching with `confirm=deploy`. The apply job creates a new plan. [Deployment and recovery](deployment/self-hosted.md).

Evaluation supports Cognito Hosted UI sign-in and a labeled shortcut. Reviewers use temporary evaluation personas. A customer deployment must configure its own identity and integrations and disable evaluation access.

```text
NEXT_PUBLIC_AEGISDESK_MODE=production
NEXT_PUBLIC_SHOW_EVALUATION_TOOLS=false
AEGISDESK_PERSONA_ISSUER_ENABLED=false
AEGISDESK_PERSONA_AUTH_ENABLED=false
AEGISDESK_AUTH_MODE=cognito
AEGISDESK_POLICY_MODE=opa
AEGISDESK_DATA_BOUNDARY_MODE=customer_strict
```

Terraform defaults to evaluation. Use `customer_mode=true` in a separate customer stack and build the frontend for that mode. Configure the Cognito client, issuer, group and team claims, and OPA. Integration secrets stay server-side. Automated Secrets Manager delivery is not implemented.

## Security, Privacy, And Boundaries

The API derives role/team from verified claims. S3 blocks public access and serves through CloudFront origin access control. The public HTTPS endpoint relies on backend authentication. Runtime IAM scopes state, logs, and identity resources. Cost Explorer and configurable log-query permissions need explicit review.

Redaction runs before external model routing. `customer_strict` blocks external model calls and fixture workflows, and needs separate network controls. Replay/storage can contain sensitive operational input. Pattern-based redaction is not complete DLP. Incident timelines are mutable. [Security model](security/security-overview.md), [data handling](security/data-handling.md), and [threat model](security/threat-model.md).

## Observability And Cost

Structured logs capture route, status, duration, trace ID when available, and a separate request correlation ID. Readiness checks cover store and policy. OpenTelemetry can export to local Jaeger. No hosted trace export, managed dashboard, alarm response drill, or SLO attainment is claimed. [Observability evidence](evidence/live-operations.md) and [trace/export limitations](evidence/trace-sample.md).

No always-on AWS compute is required. Prompt limits, role quotas, Bedrock token limits/kill switch, Cost Explorer caching, bounded log queries, API throttling, and short log retention limit exposure. The AWS Budget records a threshold. It does not stop spend. Costs depend on traffic, tokens, storage, and queries. [Cost model](deployment/self-hosted.md#expected-cost).

## Cleanup And Recovery

`docker compose down` stops local services while preserving the data volume. Export required audit/case evidence and review backups before deleting data. For AWS, review the [teardown procedure](deployment/self-hosted.md#teardown), retained state/bucket versions, and external Jira records before an intentional destroy.

Policy failures block mutations. Ambiguous ticket outcomes require reconciliation rather than blind redispatch. Rollback/recovery instructions are documented, but no hosted recovery drill is claimed. [Operational runbooks](operations/README.md) and [incident recovery](operations/incident-workflow.md#failure-and-recovery).

## Known Limitations And Next Work

- Public reviewer personas remain enabled. Enterprise identity federation and a customer rollout are not verified.
- Hosted case writes and live CloudWatch/Jira/ServiceNow workflows need verification. Integration configuration is not a connection test.
- The browser still fetches all case summary pages. Case retention, tested restores, immutable archives and unified incident/chat export remain open.
- Case AI analysis, ticket updates, cloud mitigation, and authenticated production MCP transport are not implemented. Deterministic guidance and operator hypotheses are not verified root causes.

To validate a hosted deployment, verify one real sandbox workflow end-to-end, exercise hosted write/recovery and retention, then verify hosted trace export and alert delivery. [Full limitations](support/known-limitations.md) and [readiness matrix](architecture/production-readiness-matrix.md).

## Repository Structure

```text
apps/web/                 Incident workspace, chat/governance, marketing, browser tests
services/api/             API, auth, policy, adapters, persistence, model routing, tests
services/mcp-tools/       Governed HTTP listener and separate stdio fixtures
policies/                 Rego policies and tests
evals/                    Safety and control evaluations
infra/terraform/          AWS infrastructure and deployment state configuration
infra/docker/             Local runtime assets
infra/helm/               Optional Kubernetes packaging outside the hosted deployment
docs/architecture/        System, API, audit, tradeoff, and readiness docs
docs/adrs/                Architecture decision records
docs/deployment/          Self-hosted setup, rotation, recovery, and teardown
docs/operations/          Failure runbooks and incident lifecycle
docs/security/            Privacy, governance, boundary, and threat model
docs/integrations/        Adapter contracts and MCP notes
docs/knowledge/           Packaged runbooks and source metadata
docs/evidence/            Dated validation, live evidence, and real screenshots
docs/product/             Use cases, positioning, pilot scope, and ROI assumptions
docs/sales/               Buyer brief and evaluation materials
```

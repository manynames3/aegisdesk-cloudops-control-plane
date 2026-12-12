# Self-Hosted Deployment

## Option 1: Docker Compose

Docker Compose starts the web UI, API, OPA, Jaeger, and persistent API data volume.

```bash
cp .env.example .env
docker compose up --build
```

Open:

- Web: `http://localhost:3000`
- API: `http://localhost:8000/health`
- OPA: `http://localhost:8181`
- Jaeger: `http://localhost:16686`

## Option 2: Direct Local Run

```bash
cd services/api
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

```bash
cd apps/web
npm install
npm run dev
```

## Option 3: AWS Terraform

The Terraform path provisions:

- S3 private static site bucket
- CloudFront distribution
- Lambda API
- HTTP API Gateway with throttling
- Cognito user pool and Hosted UI
- DynamoDB state table
- Read-only Cost Explorer access and evaluation-only Bedrock invocation
- CloudWatch logs
- AWS Budget guardrail

Terraform defaults to a public evaluation. Use a dedicated account or isolated environment, backend state and user pool for a customer pilot. Persist `customer_mode = true` in the stack's Terraform inputs for every plan and apply. Never grant the public stack access to customer logs.

Customer mode disables reviewer issuance and Bedrock, removes both grants from Lambda, restricts browser origins to the distribution, selects strict routing and enables DynamoDB point-in-time recovery (additional cost). It does not configure external SSO federation, provision customer users, install Jira credentials or validate provider connectivity. Tagged Cost Explorer requests remain enabled.

Build the Lambda package first:

```bash
scripts/build-lambda-package.sh
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform plan
```

Apply only after reviewing the plan and cost impact:

```bash
terraform -chdir=infra/terraform apply
```

## Required AWS Permissions

The deployment principal needs permission to manage:

- S3 buckets and bucket policies
- CloudFront distributions and invalidations
- Lambda functions and execution roles
- API Gateway HTTP APIs
- Cognito user pools, clients, and domains
- DynamoDB tables
- IAM roles and policies for the application
- CloudWatch log groups
- AWS Budgets
- Bedrock invoke permissions for the approved model ID
- Cost Explorer read-only access

Review the broad deployment role separately from the runtime role. Lambda can access its own state table and logs; Cost Explorer uses a wildcard resource with application-level tag filtering. Never treat an incident's resource field as an IAM filter.

Minimum runtime permission shape:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:Query",
        "dynamodb:Scan",
        "dynamodb:DeleteItem"
      ],
      "Resource": "arn:aws:dynamodb:REGION:ACCOUNT_ID:table/AEGISDESK_TABLE"
    },
    {
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:Converse"],
      "Resource": "arn:aws:bedrock:REGION::foundation-model/amazon.nova-lite-v1:0"
    },
    {
      "Effect": "Allow",
      "Action": ["ce:GetCostAndUsage"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:StartQuery", "logs:GetQueryResults", "logs:StopQuery"],
      "Resource": "arn:aws:logs:REGION:ACCOUNT_ID:log-group:CUSTOMER_LOG_GROUP:*"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/lambda/AEGISDESK_FUNCTION:*"
    }
  ]
}
```

## Expected Cost

For light usage, the AWS shape is designed to stay low cost because it uses serverless services and no always-on compute. Main cost drivers are:

- CloudFront/S3 traffic
- Lambda/API Gateway requests
- DynamoDB reads/writes
- Bedrock token usage when enabled
- Cost Explorer API usage
- CloudWatch logs

Use the Terraform budget variable to set a tracking threshold, not a spending cap:

```bash
terraform -chdir=infra/terraform apply -var='monthly_budget_usd=5'
```

For a strict local-only install, keep Bedrock and Cost Explorer disabled.

## Required Environment Variables

Start from `.env.example`; it includes the local evaluation defaults and the production-mode switches.

Core:

```bash
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
NEXT_PUBLIC_AEGISDESK_MODE=evaluation
NEXT_PUBLIC_SHOW_EVALUATION_TOOLS=true
AEGISDESK_POLICY_MODE=opa
OPA_URL=http://opa:8181
AEGISDESK_AUTH_SECRET=replace-with-strong-secret
AEGISDESK_DB_PATH=/app/data/aegisdesk.db
AEGISDESK_MAX_REQUEST_CHARS=2000
AEGISDESK_QUOTA_WINDOW_SECONDS=86400
```

Cognito Hosted UI (supply your own values, including the HTTPS pool issuer):

```bash
AEGISDESK_COGNITO_USER_POOL_ID=
AEGISDESK_COGNITO_CLIENT_ID=
AEGISDESK_COGNITO_HOSTED_UI_DOMAIN=
AEGISDESK_COGNITO_REGION=us-east-1
AEGISDESK_AUTH_MODE=cognito
AEGISDESK_JWT_ISSUER=
AEGISDESK_JWT_AUDIENCE=
```

For non-Cognito API clients, `AEGISDESK_AUTH_MODE=jwks` verifies RS256 tokens against the configured `AEGISDESK_JWKS_PUBLIC_KEY_PEM`, key ID, issuer and audience. This is not the browser SSO integration. Protected workspaces reject HMAC and implicit policy fallback.

AWS state and models:

```bash
AEGISDESK_STORE_BACKEND=dynamodb
AEGISDESK_DYNAMODB_TABLE=
AEGISDESK_ENABLE_BEDROCK=true
AEGISDESK_BEDROCK_MODEL_ID=us.amazon.nova-lite-v1:0
AEGISDESK_ENABLE_COST_EXPLORER=true
AEGISDESK_COST_CACHE_TTL_SECONDS=21600
AEGISDESK_DATA_BOUNDARY_MODE=evaluation
```

Ticketing and audit controls:

```bash
AEGISDESK_TICKET_ADAPTER=local
AEGISDESK_JIRA_BASE_URL=
AEGISDESK_JIRA_EMAIL=
AEGISDESK_JIRA_API_TOKEN=
AEGISDESK_JIRA_PROJECT_KEY=
AEGISDESK_JIRA_ISSUE_TYPE=Task
AEGISDESK_SERVICENOW_INSTANCE_URL=
AEGISDESK_SERVICENOW_USERNAME=
AEGISDESK_SERVICENOW_PASSWORD=
AEGISDESK_SERVICENOW_ASSIGNMENT_GROUP=
AEGISDESK_SERVICENOW_TABLE=incident
AEGISDESK_INCIDENT_CONTEXT_ADAPTER=local_fixture
AEGISDESK_CLOUDWATCH_LOG_GROUP=
AEGISDESK_CLOUDWATCH_LOGS_REGION=us-east-1
AEGISDESK_CLOUDWATCH_QUERY_LOOKBACK_MINUTES=60
AEGISDESK_CLOUDWATCH_QUERY_LIMIT=20
AEGISDESK_AUDIT_RETENTION_DAYS=30
AEGISDESK_AUDIT_EXPORT_MAX_EVENTS=500
```

Disable external models:

```bash
AEGISDESK_ENABLE_BEDROCK=false
AEGISDESK_CLOUD_MODEL_KILL_SWITCH=true
```

Customer strict data boundary:

```bash
AEGISDESK_DATA_BOUNDARY_MODE=customer_strict
AEGISDESK_ENABLE_BEDROCK=false
AEGISDESK_CLOUD_MODEL_KILL_SWITCH=true
AEGISDESK_INCIDENT_CONTEXT_ADAPTER=cloudwatch
AEGISDESK_TICKET_ADAPTER=jira # or servicenow
```

Strict mode blocks external model routing before any Bedrock call, disallows local fixture incident data, and reports the boundary state in the Admin setup checklist.

## Connect Auth

Recommended production path:

1. Configure the pool and app client including callback and logout origins. Terraform uses Cognito; external federation requires extra setup.
2. Assign each user an `employee`, `manager` or `admin` group and an administrator-controlled `custom:team`. Do not give the app client write access to team membership.
3. Match the Cognito issuer and app client ID, and supply a working OPA endpoint or binary.
4. Disable local persona issuance.
5. Set the web app to production mode so users see the SSO entry point instead of evaluation personas.

```bash
NEXT_PUBLIC_AEGISDESK_MODE=production
NEXT_PUBLIC_SHOW_EVALUATION_TOOLS=false
AEGISDESK_PERSONA_ISSUER_ENABLED=false
AEGISDESK_PERSONA_AUTH_ENABLED=false
AEGISDESK_POLICY_MODE=opa
AEGISDESK_DATA_BOUNDARY_MODE=customer_strict
```

## Connect Ticketing

Use the local adapter for evaluation or enable Jira for a real pilot workflow:

```bash
AEGISDESK_TICKET_ADAPTER=jira
AEGISDESK_JIRA_BASE_URL=https://your-domain.atlassian.net
AEGISDESK_JIRA_EMAIL=cloudops-bot@example.com
AEGISDESK_JIRA_API_TOKEN=replace-with-secret
AEGISDESK_JIRA_PROJECT_KEY=OPS
```

The Jira adapter creates an issue through Jira REST API v3 and returns the external ticket ID, status, team, severity, adapter, source system, and ticket URL.

For ServiceNow:

```bash
AEGISDESK_TICKET_ADAPTER=servicenow
AEGISDESK_SERVICENOW_INSTANCE_URL=https://your-instance.service-now.com
AEGISDESK_SERVICENOW_USERNAME=aegisdesk.integration
AEGISDESK_SERVICENOW_PASSWORD=replace-with-secret
AEGISDESK_SERVICENOW_ASSIGNMENT_GROUP=
AEGISDESK_SERVICENOW_TABLE=incident
```

The ServiceNow adapter creates a record through the Table API and returns the ticket number, sys_id, status, adapter, source system, and record URL. If Jira or ServiceNow is selected but missing configuration, or if the external API fails at runtime, AegisDesk does not fabricate success; the tool result is blocked and the failure is preserved in the audit trail.

## Connect Incident Context

Use the local fixture source for evaluation, or connect CloudWatch Logs for a real incident workflow:

```bash
AEGISDESK_INCIDENT_CONTEXT_ADAPTER=cloudwatch
AEGISDESK_CLOUDWATCH_LOG_GROUP=/aws/lambda/your-service
AEGISDESK_CLOUDWATCH_LOGS_REGION=us-east-1
AEGISDESK_CLOUDWATCH_QUERY_LOOKBACK_MINUTES=60
AEGISDESK_CLOUDWATCH_QUERY_LIMIT=20
```

The deployed role needs read-only Logs Insights permissions:

- `logs:StartQuery`
- `logs:GetQueryResults`
- `logs:StopQuery`

Terraform requires `customer_mode=true`, `incident_context_adapter="cloudwatch"` and one explicit `incident_cloudwatch_log_group` name. It derives a scoped ARN in the same account and region and rejects a conflicting or wildcard ARN. Failed queries do not fall back to fixture data.

Supported incident adapters:

- `LocalFixtureIncidentAdapter`
- `CloudWatchIncidentAdapter`
- `DatadogIncidentAdapter`

The adapter should load read-only evidence and return incident ID, source, query, log group or index, entries, and suspected cause.

## Connect Access Requests

Implement the `AccessRequestAdapter` interface:

- `LocalApprovalAdapter`
- `OktaGroupRequestAdapter`
- `IAMIdentityCenterAdapter`

The adapter should route requests to the system of record for temporary access, then return approval ID, resource, permission, expiry, and status.

## Backup And Restore

Short-term state lives in DynamoDB for hosted deployments. Recommended customer backup options:

1. Verify point-in-time recovery is enabled (Terraform enables it in customer mode). Rehearse a restore to a separate table and verify the runtime role before cutover.
2. Export audit records to S3 on a customer-approved schedule.
3. Forward CloudWatch logs to the customer's SIEM.
4. Keep Terraform state in a customer-owned backend with versioning enabled.

Restore path:

```bash
aws dynamodb restore-table-to-point-in-time \
  --source-table-name "$AEGISDESK_DYNAMODB_TABLE" \
  --target-table-name "$AEGISDESK_DYNAMODB_TABLE-restore" \
  --use-latest-restorable-time
```

After restore, update the Lambda environment variable or Terraform variable to point at the restored table, then run `/health/ready`.

## Secret Rotation

Rotate secrets on this cadence during a pilot:

| Secret | Rotation action |
| --- | --- |
| Cognito persona seed | Redeploy with a new `AEGISDESK_PERSONA_PASSWORD_SEED`; disable personas for production |
| HMAC auth secret | Rotate `AEGISDESK_AUTH_SECRET`; invalidate old local tokens |
| Jira API token | Rotate in Atlassian, update runtime secret, retry adapter contract test |
| ServiceNow password/token | Rotate in ServiceNow, update runtime secret, retry adapter contract test |
| JWKS keys | Publish new key, overlap old/new verification, then retire old key |

Never commit runtime secrets. Use GitHub environment secrets or a customer secret manager.

## Teardown

For the AWS path:

```bash
terraform -chdir=infra/terraform destroy
```

Before destroy:

- Export required audit evidence
- Confirm the S3 frontend bucket can be emptied
- Confirm DynamoDB backup/PITR requirements
- Remove Cognito test users if personas were enabled
- Confirm Budget and CloudWatch log group deletion is acceptable

## Verification Checklist

Before opening access:

- Verify green push CI on the current main commit. The deploy job creates a fresh plan and rejects deletions, replacements and downgrades from customer mode. The preflight plan is not promoted.
- Check `/health/ready` for policy and storage readiness, and `/setup/status` for the expected mode and disabled state controls. For customers verify disabled personas and `customer_strict`.
- Confirm anonymous `GET /incidents` returns 401, the distribution origin can preflight PATCH, and both home and marketing pages match the build after invalidation.
- With separate test accounts, verify SSO, group and team isolation, a rejected self-approval and signed-out access denial. Use a sandbox for external writes.

Review workspace settings and integration status:

- Identity configured
- Policy ready
- Audit store ready
- Bedrock enabled or intentionally blocked by customer strict mode
- Ticket creation confirmed in the sandbox if in scope; configuration is not a connection test
- Cost Explorer enabled if cost workflow is in scope
- CloudWatch configured if incident workflow is in scope
- Kill switch state visible

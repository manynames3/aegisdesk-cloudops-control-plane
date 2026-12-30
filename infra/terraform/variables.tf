variable "project_name" {
  description = "Short project name used in resource names and tags."
  type        = string
  default     = "aegisdesk"
}

variable "environment" {
  description = "Deployment environment label."
  type        = string
  default     = "portfolio"
}

variable "customer_mode" {
  description = "Require Cognito sign-in, disable reviewer access and external models, and enable DynamoDB recovery. Use a dedicated customer stack."
  type        = bool
  default     = false
}

variable "aws_region" {
  description = "AWS region for regional resources."
  type        = string
  default     = "us-east-1"
}

variable "lambda_package_path" {
  description = "Path to the Lambda zip package built by scripts/build-lambda-package.sh."
  type        = string
  default     = "../../build/aegisdesk-api-lambda.zip"
}

variable "monthly_budget_usd" {
  description = "Portfolio monthly budget guardrail."
  type        = string
  default     = "1"
}

variable "bedrock_model_id" {
  description = "Amazon Bedrock model or inference profile used for approved low-sensitivity prompts."
  type        = string
  default     = "us.amazon.nova-lite-v1:0"
}

variable "api_throttling_rate_limit" {
  description = "Default HTTP API Gateway steady-state request rate limit per second."
  type        = number
  default     = 5
}

variable "api_throttling_burst_limit" {
  description = "Default HTTP API Gateway burst request limit."
  type        = number
  default     = 20
}

variable "max_request_chars" {
  description = "Application-level prompt size limit before policy and model routing."
  type        = number
  default     = 2000
}

variable "cloud_model_kill_switch" {
  description = "When true, force approved cloud model routes back to local control handling."
  type        = bool
  default     = false
}

variable "incident_context_adapter" {
  description = "Incident evidence provider. Use local_fixture for sample data or cloudwatch for CloudWatch Logs Insights."
  type        = string
  default     = "local_fixture"

  validation {
    condition     = contains(["local_fixture", "cloudwatch"], var.incident_context_adapter)
    error_message = "Use local_fixture or cloudwatch."
  }
}

variable "incident_cloudwatch_log_group" {
  description = "CloudWatch log group queried by the incident context adapter when incident_context_adapter is cloudwatch."
  type        = string
  default     = ""
}

variable "incident_cloudwatch_log_group_arn" {
  description = "Optional override for the single configured log group ARN. Wildcard groups are not permitted."
  type        = string
  default     = ""
}

variable "incident_query_lookback_minutes" {
  description = "CloudWatch Logs Insights lookback window for incident context queries."
  type        = number
  default     = 60
}

variable "incident_query_limit" {
  description = "Maximum CloudWatch log rows returned for incident context."
  type        = number
  default     = 20

  validation {
    condition     = var.incident_query_limit >= 1 && var.incident_query_limit <= 100 && floor(var.incident_query_limit) == var.incident_query_limit
    error_message = "Use a query limit from 1 to 100."
  }
}

variable "audit_retention_days" {
  description = "Retention window for audit events in the application and DynamoDB TTL."
  type        = number
  default     = 30
}

variable "audit_export_max_events" {
  description = "Maximum audit events returned in one export."
  type        = number
  default     = 500
}

variable "allowed_cors_origins" {
  description = "Allowed browser origins for the API Gateway CORS policy."
  type        = list(string)
  default     = ["http://localhost:3000", "http://127.0.0.1:3000"]
}

variable "github_repository" {
  description = "GitHub repository allowed to assume the AWS deployment role through GitHub Actions OIDC."
  type        = string
  default     = "manynames3/aegisdesk-cloudops-control-plane"
}

variable "github_deploy_environment" {
  description = "GitHub environment name used for the manually gated AWS apply job."
  type        = string
  default     = "aws-portfolio"
}

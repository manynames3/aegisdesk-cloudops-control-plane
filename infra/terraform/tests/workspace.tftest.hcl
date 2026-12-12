mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
}

mock_provider "random" {}

run "evaluation_defaults" {
  command = plan

  assert {
    condition     = output.workspace_mode == "evaluation" && aws_lambda_function.api.environment[0].variables["AEGISDESK_PERSONA_ISSUER_ENABLED"] == "true"
    error_message = "The evaluation stack must retain reviewer access."
  }

  assert {
    condition     = contains(aws_apigatewayv2_api.http.cors_configuration[0].allow_methods, "PATCH")
    error_message = "Browsers must be able to update incident status."
  }
}

run "protected_workspace" {
  command = plan
  variables {
    customer_mode                 = true
    incident_context_adapter      = "cloudwatch"
    incident_cloudwatch_log_group = "/example/operations"
  }

  assert {
    condition = (
      output.workspace_mode == "production" &&
      aws_lambda_function.api.environment[0].variables["AEGISDESK_DATA_BOUNDARY_MODE"] == "customer_strict" &&
      aws_lambda_function.api.environment[0].variables["AEGISDESK_PERSONA_ISSUER_ENABLED"] == "false" &&
      aws_lambda_function.api.environment[0].variables["AEGISDESK_ENABLE_BEDROCK"] == "false"
    )
    error_message = "The frontend, API identity, and model boundary must agree."
  }

  assert {
    condition     = aws_dynamodb_table.state.point_in_time_recovery[0].enabled && !contains(aws_cognito_user_pool_client.web.write_attributes, "custom:team")
    error_message = "Customer stacks require recoverable storage and operator-managed team assignments."
  }
}

run "reject_public_log_queries" {
  command = plan
  variables {
    incident_context_adapter      = "cloudwatch"
    incident_cloudwatch_log_group = "/example/operations"
  }
  expect_failures = [aws_lambda_function.api]
}

run "reject_broad_logs" {
  command = plan
  variables {
    customer_mode                     = true
    incident_context_adapter          = "cloudwatch"
    incident_cloudwatch_log_group     = "/example/operations"
    incident_cloudwatch_log_group_arn = "*"
  }
  expect_failures = [aws_lambda_function.api]
}

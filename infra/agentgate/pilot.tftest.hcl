mock_provider "helm" {}
variables {
  origin          = "https://gateway.example.test"
  existing_secret = "agentgate-settings"
  image           = "registry.example.test/agentgate:2"
}
run "existing_cluster" {
  command = plan
  assert {
    condition     = helm_release.agentgate.atomic && !helm_release.agentgate.create_namespace
    error_message = "Use the existing namespace and roll back failed releases."
  }
}
run "reject_plain_http" {
  command = plan
  variables {
    origin = "http://gateway.example.test"
  }
  expect_failures = [var.origin]
}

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
run "default_deny" {
  command = plan
  assert {
    condition     = length(yamldecode(helm_release.agentgate.values[0]).network.ingressPeers) == 0 && length(yamldecode(helm_release.agentgate.values[0]).network.egress) == 0
    error_message = "The gateway must start isolated."
  }
}
run "explicit_destinations" {
  command = plan
  variables {
    network_policy_yaml = yamlencode(yamldecode(file("../../ops/agentgate/network.example.yaml")).network)
  }
  assert {
    condition     = yamldecode(helm_release.agentgate.values[0]).network.egress[1].ports[0].port == 5432
    error_message = "Pass the approved network destinations to the chart."
  }
}

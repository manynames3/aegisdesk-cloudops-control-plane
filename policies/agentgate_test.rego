package aegisdesk.agentgate_test

import data.aegisdesk.agentgate.decision

request := {"role": "employee", "scope": "triage", "team": "a", "resource_team": "a", "environment": "dev", "environments": ["dev"], "tool": "incident_evidence_lookup"}

test_read if decision.decision == "allow" with input as request
test_cross_team if decision.decision == "deny" with input as object.union(request, {"resource_team": "b"})
test_environment if decision.decision == "deny" with input as object.union(request, {"environment": "prod"})

test_terraform if {
	decision.decision == "allow" with input as object.union(request, {"tool": "terraform_plan_summary"})
	decision.decision == "deny" with input as object.union(request, {"tool": "terraform_policy_check", "scope": "audit"})
}

test_independent_review if {
	decision.decision == "approval_required" with input as object.union(request, {"tool": "approval_request_create", "scope": "release"})
	decision.decision == "deny" with input as object.union(request, {"tool": "approve", "scope": "release", "role": "manager"})
	decision.decision == "allow" with input as object.union(request, {"tool": "approve", "scope": "reviewer", "role": "manager"})
}

test_event_access if {
	decision.decision == "allow" with input as object.union(request, {"scope": "audit", "role": "manager", "tool": "audit_log_search"})
	decision.decision == "deny" with input as object.union(request, {"scope": "audit", "tool": "audit_log_search"})
}

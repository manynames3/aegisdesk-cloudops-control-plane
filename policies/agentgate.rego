package aegisdesk.agentgate

default decision := {"decision": "deny", "reason": "scope_denied"}

eligible if {
	input.team == input.resource_team
	input.environment in input.environments
	input.role in {"employee", "manager", "admin"}
}

decision := {"decision": "allow", "reason": "incident_read"} if {
	eligible
	input.scope == "triage"
	input.tool == "incident_evidence_lookup"
	chat := data.aegisdesk.chat_policy.decision with input.intent as "incident_triage"
	chat.decision == "allow"
}

decision := {"decision": "allow", "reason": "terraform_read"} if {
	eligible
	input.scope in {"triage", "release"}
	input.tool in {"terraform_plan_summary", "terraform_policy_check"}
}

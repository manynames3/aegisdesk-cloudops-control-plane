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

decision := {"decision": "approval_required", "reason": "simulation_only"} if {
	eligible
	input.scope == "release"
	input.tool == "approval_request_create"
}

decision := {"decision": "allow", "reason": "human_review"} if {
	eligible
	input.scope == "reviewer"
	input.role in {"manager", "admin"}
	input.tool in {"review_queue", "approve", "reject", "simulate", "withdraw", "review_trace"}
}

decision := {"decision": "allow", "reason": "audit_read"} if {
	eligible
	input.scope == "audit"
	input.role in {"manager", "admin"}
	input.tool == "audit_log_search"
}

decision := {"decision": "allow", "reason": "connector_read"} if {
	eligible
	input.scope == "triage"
	input.tool in {"aws_alarm_summary", "k8s_workload_health", "k8s_incident_timeline", "github_pr_risk_summary"}
}

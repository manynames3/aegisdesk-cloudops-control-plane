package aegisdesk.agentgate_test

import data.aegisdesk.agentgate.decision

request := {"role": "employee", "scope": "triage", "team": "a", "resource_team": "a", "environment": "dev", "environments": ["dev"], "tool": "incident_evidence_lookup"}

test_read if decision.decision == "allow" with input as request
test_cross_team if decision.decision == "deny" with input as object.union(request, {"resource_team": "b"})
test_environment if decision.decision == "deny" with input as object.union(request, {"environment": "prod"})

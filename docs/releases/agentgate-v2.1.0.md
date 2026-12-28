# AgentGate MCP 2.1.0

The gateway still has nine tools. An approval permits one local simulation. Neither the tools nor the reviewer console can change infrastructure. The operator jobs below run separately.

## Release criteria

| Control | Local acceptance test | What the site owner must verify |
| --- | --- | --- |
| Recovery after worker loss | Run three synchronous-cluster members in separate kind zones. Stop the primary worker. The optional CloudNativePG profile must elect a new writer, preserve all acknowledged audit IDs and resume audited requests within 180 seconds. Verify rejoin. | Place replicas, disks and ingress in real independent failure domains. Test quorum, fencing and recovery with the site's storage and identity service. |
| Emergency access | Suspend the requester or reviewer. Reject existing tokens, invalidate approvals, rotate a service client secret and require fresh authentication after resumption. | Exercise the actual identity provider and named operator accounts. |
| Audit integrity | Export committed events through a separate read-only login. Verify an externally retained receipt. Reject changes, truncation, reordering, wrong keys and overwrites. | Test retention lock, key rotation, missing snapshot detection and access separation. |
| Admission | Enforce shared aggregate and direct-peer verification limits across two replicas, reject excess with 429, then resume. Alert on admission pressure and storage failure. | Limit original sources at the trusted ingress and deliver test alerts to the on-call receiver. |
| Capacity | During drain, complete 810 calls in a two-minute schedule including a 15-second burst. Require zero errors, p95 under two seconds and maximum under five seconds. Exercise saturation and recovery separately. | Repeat at the expected peak with realistic credentials, sources, concurrency and soak duration. |
| Network | The chart defaults to isolation. Verify denied ingress and egress alongside successful authorized traffic. | Confirm the CNI enforces policy, review additive policies and test DNS, egress, monitoring and TLS paths. |
| Disaster recovery | Compare restored audit, approval and access rows. Replay WAL to a named recovery point excluding later events. Roll back a Helm settings change and verify service. | Rehearse the backup retention window, previous image and database restoration, and reconciliation of access changes. |
| Independent review | Review the implementation and acceptance tests against the release criteria. | Obtain independent review of the authorized staging deployment before admitting real traffic. |

## Upgrade from 2.0

1. Record the current image digest, Helm values, identity settings, policy revision and access records. Save a verified backup. Drain traffic and stop the old listeners before migration. Older binaries expect schema 2.
2. Run the [owner migration](../integrations/agentgate-v2.md#database-and-identity-boundaries) once. Schema 3 adds the access table and two indexes. Allow for index creation on large event tables. Grant the runtime role SELECT on ag_access, and prepare separate operator and archive credentials.
3. Supply [explicit network rules](../integrations/agentgate-v2.md#install-in-an-existing-environment) before starting the new replicas. Run doctor, check readiness and verify a test request and its independently archived event. Keep the version 2 settings format.
4. For a failed schema upgrade, keep traffic closed, preserve the failed database for reconciliation and restore the previous backup to a separate database. Restore its matching image and settings together. Before reopening, reconcile suspensions, revoked tokens and consumed approvals since the backup. Disable affected identities at the issuer and wait out outstanding token lifetimes. Invalidate uncertain approvals. A Helm rollback alone cannot undo a database migration.

Follow the [exercise instructions](../integrations/agentgate-v2.md#exercise-the-deployment) and retain the [site acceptance evidence](agentgate-v2.0.0.md#before-admitting-real-traffic). A local kind cluster shares a single host and cannot establish a production availability guarantee.

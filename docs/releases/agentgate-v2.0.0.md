# AgentGate MCP 2.0 deployment checklist

Use this checklist to evaluate the self-hosted build. The [sandbox](../integrations/agentgate-v2.md#run-a-disposable-team) runs without cloud credentials. A passing sandbox run establishes a baseline for the application. Deployment approval belongs to the target environment's owners.

## Changes from 1.0

- The shared service uses OAuth access tokens and PostgreSQL. The reviewer signs in through a separate PKCE client. Client and reviewer tokens have different audiences.
- The shared profile adds Kubernetes workload health, an incident timeline, GitHub pull request risk and a local alarm simulator to the five original tools. Discovery depends on the caller and configured sources. Approval still authorizes one simulation. No tool can change infrastructure.
- The SQLite walkthrough remains available. Set up a new shared database and identities using the [installation guide](../integrations/agentgate-v2.md#install-in-an-existing-environment). Keep demo credentials, pending requests and approval records out of the new environment.
- The shared service runs independently of the AegisDesk Lambda and the stdio fixture. Its [architecture decision](../adrs/014-agentgate-shared.md) explains the storage and trust boundaries.

## Before admitting real traffic

Record the image digest, source commit, policy revision, configuration revision, test date and responsible reviewers. Store evidence in an access-controlled location. Omit tokens, raw plans, secret values and raw HTTP captures.

| Gate | What to verify in authorized staging | Evidence to keep |
| --- | --- | --- |
| Build | Match the deployment image to the scanned build. Check the inventory and control report for the candidate source tree. | Image digest, CI run and scan results |
| Storage | Back up the database. Migrate with the owner, then run the check below with the runtime role. Confirm all replicas become ready. | Schema versions, policy revision and readiness status |
| Identity | Sign in as a real reviewer and confirm the provider enforces the configured second factor. Confirm a service identity cannot use the reviewer queue and an ungranted identity gets no tools. | Provider authentication event and sanitized outcomes |
| Sources | Compare a known private PR with its file counts. Compare one scoped workload with its deployment and event records. Review actual token grants and namespace permissions. | Counts, truncation flags and scoped permission review |
| Approval | Import a sanitized test review. Request one simulation, approve as a different person, generate the report once and confirm that a retry cannot generate a second report. | Request ID and ordered audit outcomes |
| Network and telemetry | Confirm HTTPS, trusted certificates, source limits and restricted egress. Verify health and metrics are private. Check the alert receiver and inspect traces and logs for synthetic markers. | Ingress policy, alert receipt and redaction results |
| Capacity and recovery | Define peak load, latency, error rate and recovery objectives first. Test a representative workload across actual failure domains. Restore a backup separately. Rehearse the site's approved failover procedure and compare acknowledged audit IDs. | Targets, p95, errors, recovery time and any lost events |
| Review | Have an independent reviewer inspect the configuration, privileges and test results. Assign owners to any exceptions before rollout. | Review record and release decision |

Use the intended staging context and namespace explicitly. These commands assume a Helm release and namespace both named `agentgate`. They read status and run the diagnostic inside one serving pod.

```sh
kubectl --context "${STAGING_CONTEXT:?set the authorized context}" -n agentgate rollout status deployment/agentgate --timeout=120s
kubectl --context "${STAGING_CONTEXT:?}" -n agentgate get pods -l app.kubernetes.io/instance=agentgate -o wide
kubectl --context "${STAGING_CONTEXT:?}" -n agentgate exec deployment/agentgate -- python -m app.agentgate.ops doctor
```

The diagnostic checks the gateway's dependencies, runtime grants and presence of connector credentials. It cannot certify an upstream's access policy. The [disposable cluster test](../integrations/agentgate-v2.md#exercise-the-deployment) changes database grants and drains a worker inside its own kind cluster. Keep those tests isolated from shared environments.

## Rollback

If the deployment fails a gate, keep traffic on the last verified version. If traffic has switched, stop new requests and preserve the latest audit data before rollback. Restore a compatible image, settings and database together. Reconcile approvals and single-use reports issued since the backup before reopening traffic. Recheck identity, readiness, audit continuity and a scoped read with the restored service.

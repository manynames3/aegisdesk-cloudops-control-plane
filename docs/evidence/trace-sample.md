# Trace Sample

Every chat response includes a `trace_id` field, and request replay preserves it alongside redaction, policy, routing, sources, and audit events. Without a configured trace exporter it can be `trace-unavailable`. The separate server-generated request correlation ID does not prove trace export.

## Captured Local Export

On December 12, 2026, [the trace smoke test](../../scripts/smoke-trace.py) sent a synthetic chat through the FastAPI test client, in-memory SQLite and OPA. A loopback OTLP/HTTP receiver decoded the exported protobuf. The test checked the response trace ID, correlation header and chat span request ID, and checked that the test token and prompt did not appear in the spans. This is a filtered capture, not a hosted trace, latency benchmark or proof of complete redaction.

```bash
services/api/.venv/bin/python scripts/smoke-trace.py --opa "$(command -v opa)"
```

Omit `--opa` for the CI smoke test using local Python policy. IDs and durations vary on each run.

```json
{
  "policy_mode": "opa_subprocess",
  "request_id": "req-098d9844af3f4ff8897f8277cb274840",
  "trace_id": "3b05e48aa1662793ccdf5d53fb9d36ed",
  "spans": [
    {
      "name": "POST /chat",
      "span_id": "9f7a9e4dad94f706",
      "parent": "",
      "duration_us": 104491
    },
    {
      "name": "aegisdesk.chat",
      "span_id": "618fd9c28c8b121d",
      "parent": "9f7a9e4dad94f706",
      "duration_us": 101133
    },
    {
      "name": "aegisdesk.redaction",
      "span_id": "d56f2686a1c4c9dd",
      "parent": "618fd9c28c8b121d",
      "duration_us": 92
    },
    {
      "name": "aegisdesk.policy.chat",
      "span_id": "3f7340903832d354",
      "parent": "618fd9c28c8b121d",
      "duration_us": 22630
    },
    {
      "name": "aegisdesk.policy.model_route",
      "span_id": "d0140c3229e06475",
      "parent": "618fd9c28c8b121d",
      "duration_us": 17962
    }
  ]
}
```

## Where To Inspect It

- UI: Governance tab, select an audit event, then inspect Request Replay
- API: `GET /requests/{request_id}/replay`
- Logs: search Lambda logs by `trace_id` or `X-AegisDesk-Error-ID`
- Local tracing: run Docker Compose and open Jaeger at `http://localhost:16686`

## Production Next Step

For a customer pilot, export one OpenTelemetry trace from the customer environment and attach a screenshot or JSON span export to this evidence folder.

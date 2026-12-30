"""Verify a real OTLP/HTTP export and print only span identifiers, names and timings."""

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from test_runtime import configure_test_runtime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--opa", type=Path, help="Use a local OPA executable with the checked-in policies.")
    args = parser.parse_args()
    configure_test_runtime()
    if args.opa:
        os.environ.update(
            AEGISDESK_POLICY_MODE="opa",
            AEGISDESK_OPA_EXECUTABLE=str(args.opa.resolve()),
            AEGISDESK_OPA_POLICY_PATH=str(ROOT / "policies"),
            AEGISDESK_OPA_TIMEOUT_SECONDS="5",
        )

    spans = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/v1/traces":
                self.send_error(404)
                return
            data = self.rfile.read(int(self.headers["Content-Length"]))
            for resource in ExportTraceServiceRequest.FromString(data).resource_spans:
                for scope in resource.scope_spans:
                    spans.extend(scope.spans)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://127.0.0.1:{server.server_port}/v1/traces"
        from app.main import app
        from fastapi.testclient import TestClient

        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with TestClient(app) as client:
                ready = client.get("/health/ready").raise_for_status().json()
                token = client.post("/auth/persona-token", json={"role": "employee"}).raise_for_status().json()
                response = client.post(
                    "/chat",
                    headers={"Authorization": f"Bearer {token['access_token']}"},
                    json={"message": "Checkout is timing out. What should I check first?"},
                ).raise_for_status()
            assert trace.get_tracer_provider().force_flush(timeout_millis=5000)
        finally:
            server.shutdown()
            thread.join()

    result = response.json()
    assert result["request_id"] == response.headers["X-AegisDesk-Correlation-ID"]
    matching = [s for s in spans if s.trace_id.hex() == result["trace_id"]]
    assert {"POST /chat", "aegisdesk.chat", "aegisdesk.redaction", "aegisdesk.policy.chat",
            "aegisdesk.policy.model_route"} <= {s.name for s in matching}
    chat = next(s for s in matching if s.name == "aegisdesk.chat")
    assert any(a.key == "aegisdesk.request_id" and a.value.string_value == result["request_id"] for a in chat.attributes)
    assert all(token["access_token"] not in str(s) and "Checkout is timing out" not in str(s) for s in spans)
    print(json.dumps({
        "policy_mode": ready["details"]["policy"]["mode"],
        "request_id": result["request_id"],
        "trace_id": result["trace_id"],
        "spans": [
            {"name": s.name, "span_id": s.span_id.hex(), "parent": s.parent_span_id.hex(),
             "duration_us": (s.end_time_unix_nano - s.start_time_unix_nano) // 1000}
            for s in sorted(matching, key=lambda s: s.start_time_unix_nano)
            if s.name == "POST /chat" or s.name.startswith("aegisdesk.")
        ],
    }, indent=2))


if __name__ == "__main__":
    main()

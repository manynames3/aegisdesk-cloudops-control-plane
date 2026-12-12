"""Isolate destructive test resets and external adapters before importing app.main."""

import os


def configure_test_runtime() -> None:
    for key in list(os.environ):
        if key.startswith(("AEGISDESK_", "OTEL_")) or key == "OPA_URL":
            del os.environ[key]
    os.environ.update(
        AEGISDESK_DB_PATH=":memory:",
        AEGISDESK_AUTH_SECRET="isolated-test-signing-key-for-local-only",
        AEGISDESK_PERSONA_ISSUER_ENABLED="true",
        AEGISDESK_POLICY_MODE="python",
    )

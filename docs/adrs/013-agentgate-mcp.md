# ADR 013 · Governed local MCP access

Use a dedicated stateless Streamable HTTP listener on loopback. The Python SDK's low-level server permits principal-specific discovery and safe validation errors. Retain the existing stdio fixture independently. No registration on the deployed Lambda. Reuse scoped AegisDesk storage and require actual OPA on this path. No fallback to Python.

Each request carries an expiring random local bearer credential. Only its verifier and server-side grants belong in the registry. Client names and session IDs convey no authority. Reject nonlocal origins. Upstream credentials, persona issuance and dispatch routes stay outside the listener. Local processes running as the same OS user can read one another's files, so this profile is only for fictional data. Hosted access requires separate OAuth resource tokens, isolation and DynamoDB transaction tests.

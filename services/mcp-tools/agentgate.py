"""Local governed listener. Never import the preview server or the dispatch API."""

import asyncio
import hmac
import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from functools import partial

import anyio
import uvicorn
from app.agentgate import access, telemetry
from app.agentgate.admission import Admission, Busy
from app.agentgate.core import Blocked, Gateway, authenticate, digest
from app.agentgate.dispatch import TOOLS, dispatch, visible
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


def create_app():
    gateway = Gateway()
    server = Server("agentgate", version="2.1.0")
    origin = gateway.config.origin
    shared = gateway.config.profile != "demo"
    hosts = [origin.split("://")[1]] if shared else ["127.0.0.1:*", "localhost:*"]
    origins = [origin] if shared else ["http://127.0.0.1:*", "http://localhost:*"]
    manager = StreamableHTTPSessionManager(
        app=server,
        stateless=True,
        json_response=True,
        max_request_body_size=16384,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=origins,
        ),
    )

    @server.list_tools()
    async def tools():
        p = server.request_context.request.scope["principal"]

        def allowed():
            return [
                types.Tool(
                    name=name,
                    description=t.description,
                    inputSchema=t.inputs.model_json_schema(),
                    outputSchema=t.outputs.model_json_schema(),
                    annotations=types.ToolAnnotations(
                        readOnlyHint=name != "approval_request_create"
                    ),
                )
                for name, t in TOOLS.items()
                if visible(gateway, p, name)
            ]

        try:
            return await anyio.to_thread.run_sync(allowed)
        except Exception:  # noqa: BLE001 - withhold discovery on policy or storage failure
            return []

    @server.call_tool(validate_input=False)
    async def invoke(name, arguments):
        p = server.request_context.request.scope["principal"]
        try:
            return await anyio.to_thread.run_sync(dispatch, gateway, p, name, arguments)
        except Exception as exc:  # noqa: BLE001 - never expose adapter exceptions to the SDK
            code = str(exc) if isinstance(exc, Blocked) else "service_unavailable"
            return types.CallToolResult(
                isError=True, content=[types.TextContent(type="text", text=code)]
            )

    class Endpoint:
        def __init__(self):
            self.admission = Admission()
            self.window = None
            self.counts = {}

        def over(self, bucket, limit):
            window = int(self.admission.clock() // 60)
            if window != self.window:
                self.window = window
                self.counts.clear()
            self.counts[bucket] = self.counts.get(bucket, 0) + 1
            return self.counts[bucket] > limit

        async def __call__(self, scope, receive, send):
            started = False

            async def respond(event):
                nonlocal started
                if event["type"] == "http.response.start":
                    started = True
                    event.setdefault("headers", []).append(
                        (b"cache-control", b"no-store")
                    )
                await send(event)

            try:
                async with asyncio.timeout(5):
                    await self.accept(scope, receive, respond)
            except ClientDisconnect:
                telemetry.reject("disconnect")
                return
            except TimeoutError:
                telemetry.reject("timeout")
                if started:
                    return
                return await JSONResponse({"error": "timeout"}, 504)(
                    scope, receive, send
                )

        async def accept(self, scope, receive, send):
            request = Request(scope, receive)
            for key, pattern, acceptable in [
                ("host", r"(localhost|127[.]0[.]0[.]1):[0-9]{1,5}", hosts),
                ("origin", r"http://(localhost|127[.]0[.]0[.]1):[0-9]{1,5}", origins),
            ]:
                values = request.headers.getlist(key)
                if (
                    (key == "host" and not values)
                    or len(values) > 1
                    or (
                        values
                        and (
                            values[0] not in acceptable
                            if shared
                            else not re.fullmatch(pattern, values[0])
                        )
                    )
                ):
                    telemetry.reject("origin")
                    return await JSONResponse({"error": "forbidden"}, 403)(
                        scope, receive, send
                    )
            headers = request.headers.getlist("authorization")
            try:
                if len(headers) != 1 or not headers[0].startswith("Bearer "):
                    raise Blocked()
                scope["principal"] = await self.admission.verify(
                    headers[0][7:],
                    partial(
                        access.verify,
                        gateway,
                        request.client.host if request.client else "",
                    )
                    if shared
                    else authenticate,
                )
            except Busy:
                telemetry.reject("admission")
                return await JSONResponse({"error": "busy"}, 429)(scope, receive, send)
            except access.AccessUnavailable:
                telemetry.reject("storage_unavailable")
                return await JSONResponse({"error": "service_unavailable"}, 503)(
                    scope, receive, send
                )
            except OSError:
                telemetry.reject("identity_unavailable")
                return await JSONResponse({"error": "identity_unavailable"}, 503)(
                    scope, receive, send
                )
            except Blocked:
                telemetry.reject("unauthorized")
                if self.over("anonymous", 60):
                    return await JSONResponse({"error": "busy"}, 429)(
                        scope, receive, send
                    )
                challenge = (
                    'Bearer resource_metadata="'
                    + origin
                    + '/.well-known/oauth-protected-resource/mcp"'
                    if shared
                    else "Bearer"
                )
                return await JSONResponse(
                    {"error": "unauthorized"},
                    401,
                    headers={"WWW-Authenticate": challenge},
                )(scope, receive, send)
            if self.over("authorized", 600):
                telemetry.reject("overload")
                return await JSONResponse({"error": "busy"}, 429)(scope, receive, send)
            if request.method != "POST":
                return await JSONResponse(
                    {"error": "post_required"}, 405, headers={"Allow": "POST"}
                )(scope, receive, send)
            body = bytearray()
            async for part in request.stream():
                if len(body) + len(part) > 16384:
                    return await JSONResponse({"error": "too_large"}, 413)(
                        scope, receive, send
                    )
                body.extend(part)
            try:
                message = json.loads(body)
                types.JSONRPCMessage.model_validate(message)
                if message.get("method") in (
                    "initialize",
                    "tools/list",
                    "tools/call",
                    "ping",
                ):
                    types.ClientRequest.model_validate(message)
                elif message.get("method") in (
                    "notifications/initialized",
                    "notifications/cancelled",
                ):
                    types.ClientNotification.model_validate(message)
                else:
                    raise ValueError()
                if message["method"] == "tools/list":
                    await anyio.to_thread.run_sync(
                        gateway.charge, scope["principal"], "discovery"
                    )
            except (OSError, sqlite3.Error):
                telemetry.reject("storage_unavailable")
                return await JSONResponse({"error": "service_unavailable"}, 503)(
                    scope, receive, send
                )
            except Blocked:
                telemetry.reject("quota")
                return await JSONResponse({"error": "rate_limited"}, 429)(
                    scope, receive, send
                )
            except (ValueError, TypeError, AttributeError, RecursionError):
                return await JSONResponse({"error": "invalid_request"}, 400)(
                    scope, receive, send
                )

            sent = False

            async def replay():
                nonlocal sent
                if sent:
                    return await receive()
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await manager.handle_request(scope, replay, send)

    @asynccontextmanager
    async def lifespan(app):
        with gateway.serving(gateway.config.pool_size):
            if not await anyio.to_thread.run_sync(gateway.ready):
                raise RuntimeError("policy_probe_failed")
            async with manager.run():
                yield

    async def metrics(request: Request):
        verifier = os.environ.get("AGENTGATE_METRICS_DIGEST")
        auth = request.headers.getlist("authorization")
        if (
            not verifier
            or len(auth) != 1
            or not auth[0].startswith("Bearer ")
            or not hmac.compare_digest(digest(auth[0][7:]), verifier)
        ):
            return Response(status_code=401)
        try:
            ready = await anyio.to_thread.run_sync(gateway.ready)
        except Exception:  # noqa: BLE001 - expose only the readiness bit
            ready = False
        return Response(
            telemetry.exposition(ready),
            media_type="text/plain; version=0.0.4",
            headers={"Cache-Control": "no-store"},
        )

    async def ready(request):
        try:
            ok = await anyio.to_thread.run_sync(gateway.ready)
        except Exception:  # noqa: BLE001
            ok = False
        return JSONResponse(
            {"ready": ok}, 200 if ok else 503, headers={"Cache-Control": "no-store"}
        )

    routes = [
        Route("/mcp", Endpoint()),
        Route("/metrics", metrics, methods=["GET"]),
        Route("/readyz", ready),
    ]
    if shared:
        from app.agentgate.console import standalone

        return standalone(gateway, routes, lifespan)
    return Starlette(routes=routes, lifespan=lifespan)


if __name__ == "__main__":
    telemetry.setup(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
    uvicorn.run(
        create_app(),
        limit_concurrency=32,
        host="0.0.0.0" if os.getenv("AGENTGATE_CONTAINER") == "1" else "127.0.0.1",
        proxy_headers=False,
        port=int(os.getenv("AGENTGATE_PORT", "9187")),
        access_log=False,
    )

"""Local governed listener. Never import the preview server or the dispatch API."""
import os
from contextlib import asynccontextmanager

import anyio
import uvicorn
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.agentgate.core import Blocked, Gateway, authenticate
from app.agentgate.dispatch import TOOLS, dispatch, visible


def create_app():
    gateway = Gateway()
    server = Server("agentgate")
    manager = StreamableHTTPSessionManager(
        app=server, stateless=True, json_response=True, max_request_body_size=16384,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
        ),
    )

    @server.list_tools()
    async def tools():
        p = server.request_context.request.scope["principal"]
        def allowed():
            return [types.Tool(name=name, description=t.description, inputSchema=t.inputs.model_json_schema(),
                               outputSchema=t.outputs.model_json_schema(), annotations=types.ToolAnnotations(readOnlyHint=True))
                    for name, t in TOOLS.items() if visible(gateway, p, name)]
        try:
            return await anyio.to_thread.run_sync(allowed)
        except Exception:
            return []

    @server.call_tool(validate_input=False)
    async def invoke(name, arguments):
        p = server.request_context.request.scope["principal"]
        try:
            return await anyio.to_thread.run_sync(dispatch, gateway, p, name, arguments)
        except Exception as exc:
            code = str(exc) if isinstance(exc, Blocked) else "service_unavailable"
            return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=code)])

    class Endpoint:
        async def __call__(self, scope, receive, send):
            headers = [v for k, v in scope["headers"] if k == b"authorization"]
            try:
                if len(headers) != 1 or not headers[0].startswith(b"Bearer "):
                    raise Blocked()
                scope["principal"] = authenticate(headers[0][7:].decode("ascii"))
            except Exception:
                return await JSONResponse({"error":"unauthorized"}, 401, headers={"WWW-Authenticate":"Bearer"})(scope, receive, send)
            await manager.handle_request(scope, receive, send)

    @asynccontextmanager
    async def lifespan(app):
        if not gateway.ready():
            raise RuntimeError("policy_probe_failed")
        async with manager.run():
            yield

    return Starlette(routes=[Route("/mcp", Endpoint())], lifespan=lifespan)


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.getenv("AGENTGATE_PORT", "8787")), access_log=False)

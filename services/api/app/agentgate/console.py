"""Same-origin reviewer console for the dedicated OAuth deployment."""

import base64
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from ..agentgate_review import review_router


def standalone(gateway, routes, lifespan):
    config = gateway.config
    identity = config.identity
    app = FastAPI(
        routes=routes,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(review_router(gateway))

    # Authorize only the exact bootstrap scripts emitted by the Next export.
    scripts = ""
    if os.getenv("AGENTGATE_WEB_ROOT"):
        root = Path(os.environ["AGENTGATE_WEB_ROOT"])
        html = (root / "gateway.html").read_bytes()
        scripts = " ".join(
            "'sha256-"
            + base64.b64encode(hashlib.sha256(script).digest()).decode()
            + "'"
            for script in re.findall(rb"<script[^>]*>(.*?)</script>", html, re.DOTALL)
            if script
        )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.getlist("host") != [
            urlsplit(config.origin).netloc
        ] or request.headers.getlist("origin") not in ([], [config.origin]):
            return Response(status_code=403)
        if request.url.path.startswith("/agentgate/") and request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 5 or int(length) > 16384:
                return Response(status_code=413)
        result = await call_next(request)
        result.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self' "
                + scripts
                + "; style-src 'self' 'unsafe-inline'; connect-src 'self' "
                + identity.issuer.split("/realms/")[0]
                + "; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return result

    @app.get("/.well-known/oauth-protected-resource/mcp")
    @app.get("/.well-known/oauth-protected-resource")
    def resource():
        return {
            "resource": config.origin + "/mcp",
            "authorization_servers": [identity.issuer],
            "bearer_methods_supported": ["header"],
        }

    @app.get("/auth/config")
    def auth():
        return {
            "issuer": identity.issuer,
            "client": identity.reviewer_client,
            "acr": identity.reviewer_acr,
            "organization": config.organization,
            "profile": config.profile,
        }

    if os.getenv("AGENTGATE_WEB_ROOT"):
        root = Path(os.environ["AGENTGATE_WEB_ROOT"])
        app.mount("/_next", StaticFiles(directory=root / "_next"))

        @app.get("/")
        def index():
            return RedirectResponse("/gateway")

        @app.get("/gateway")
        def ui():
            return FileResponse(root / "gateway.html")

    return app

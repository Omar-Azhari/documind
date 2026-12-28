"""FastAPI application factory: `uvicorn app.api.main:app`."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.routers import auth, documents, system, workspace
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, correlation_id, log_event

log = logging.getLogger("documind.api")

DESCRIPTION = """DocuMind API. All workspace routes live under `/api/w/{slug}` and are scoped to the caller's
membership. Authentication is a server-side session cookie (`dm_session`); state-changing requests must send the
CSRF token from `/api/auth/me` in the `X-CSRF-Token` header. Errors are always
`{"error": {"code", "message", "details", "request_id"}}`.

Confidence values returned for fields are documented heuristics and are **not calibrated probabilities**."""


class BodyLimit:
    """Reject request bodies above a size limit while they stream in (not after buffering)."""

    def __init__(self, app: ASGIApp, default_limit: int, upload_limit: int) -> None:
        self.app = app
        self.default_limit = default_limit
        self.upload_limit = upload_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_upload = scope["method"] == "POST" and scope["path"].endswith("/documents")
        limit = self.upload_limit if is_upload else self.default_limit
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            await self._reject(send, limit)
            return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await self._reject(send, limit)

    @staticmethod
    async def _reject(send: Send, limit: int) -> None:
        body = (
            b'{"error":{"code":"payload_too_large","message":"The request is larger than the '
            + str(limit // (1024 * 1024)).encode()
            + b' MB limit.","details":null,"request_id":null}}'
        )
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()
    app = FastAPI(
        title="DocuMind API",
        version="1.0.0",
        description=DESCRIPTION,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    install_error_handlers(app)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = request.headers.get("x-request-id", "")
        rid = rid if rid.replace("-", "").isalnum() and 8 <= len(rid) <= 64 else uuid.uuid4().hex[:16]
        token = correlation_id.set(rid)
        started = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            fields: dict[str, Any] = {
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "ms": int((time.monotonic() - started) * 1000),
            }
            if getattr(request.state, "workspace", None):
                fields["workspace"] = request.state.workspace
            if request.url.path not in ("/api/healthz",):
                log_event(log, "request", **fields)
            correlation_id.reset(token)
        response.headers["X-Request-ID"] = rid
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if response.headers.get("content-type", "").startswith("application/json"):
            response.headers.setdefault("Cache-Control", "no-store")
        if not request.url.path.startswith("/api/docs"):
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key", "X-Request-ID"],
    )
    app.add_middleware(
        BodyLimit,
        default_limit=1024 * 1024,
        upload_limit=settings.upload_max_bytes * settings.upload_max_files + 1024 * 1024,
    )
    for r in (system.router, auth.router, documents.router, workspace.router):
        app.include_router(r)
    return app


app = create_app()

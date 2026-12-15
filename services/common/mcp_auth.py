"""ASGI JWT verification middleware and RBAC helper for MCP servers."""

from __future__ import annotations

import os
from contextvars import ContextVar
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from services.common.auth import check_tool_access, verify_jwt
from services.common.metrics import day28_agent_tool_denied_total

current_claims: ContextVar[dict[str, Any] | None] = ContextVar("current_claims", default=None)

_UNAUTHENTICATED_PATHS = frozenset({"/health", "/metrics"})


def _extract_bearer_token(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name.lower() == b"authorization":
            decoded = value.decode("latin-1").strip()
            if decoded.lower().startswith("bearer "):
                token = decoded[7:].strip()
                return token or None
            return None
    return None


class JWTContextMiddleware:
    """ASGI middleware that verifies Bearer JWTs and stores claims in current_claims."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("path", "") in _UNAUTHENTICATED_PATHS:
            await self.app(scope, receive, send)
            return

        token = _extract_bearer_token(scope)
        secret = os.environ.get("JWT_SECRET", "")
        if not token or not secret:
            resp = JSONResponse({"detail": "missing or invalid token"}, status_code=401)
            await resp(scope, receive, send)
            return

        try:
            claims = verify_jwt(token, secret)
        except Exception:
            resp = JSONResponse({"detail": "invalid token"}, status_code=401)
            await resp(scope, receive, send)
            return

        ctx_token = current_claims.set(claims)
        try:
            await self.app(scope, receive, send)
        finally:
            current_claims.reset(ctx_token)


def require_tool(tool: str) -> dict[str, Any]:
    """Verify current request claims allow calling `tool`, or increment denied metric and raise."""
    claims = current_claims.get()
    if not claims:
        raise PermissionError("unauthenticated")

    role = str(claims.get("role", ""))
    allowed = False
    try:
        allowed = bool(check_tool_access(role, tool))
    except PermissionError:
        allowed = False

    if not allowed:
        day28_agent_tool_denied_total.labels(tool=tool, role=role).inc()
        raise PermissionError(f"role {role!r} is not allowed to call {tool!r}")

    return claims

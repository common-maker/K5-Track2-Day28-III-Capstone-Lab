"""MCP actions server: idempotent credit request creation in Postgres."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

import prometheus_client
import psycopg
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP

from services.common.mcp_auth import JWTContextMiddleware, require_tool

MAX_REQUESTED_VND = 5_000_000_000
_ACCOUNT_ID_RE = re.compile(r"^C-\d+$")

mcp = FastMCP("mcp-actions")


def _connect_pg() -> psycopg.Connection[Any]:
    dsn = os.environ.get("APP_DB_DSN")
    if dsn:
        return psycopg.connect(dsn)
    return psycopg.connect(
        host=os.environ.get("PGHOST", "postgres"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=os.environ.get("PGDATABASE", "capstone"),
        user=os.environ.get("PGUSER", "agent_app"),
        password=os.environ.get("APP_DB_PASSWORD", ""),
    )


def validate_credit_request_args(
    account_id: str,
    requested_vnd: int,
    reason: str,
    idempotency_key: str,
) -> None:
    """Validate arguments for create_credit_request, raising ValueError on invalid input."""
    if not isinstance(account_id, str) or not _ACCOUNT_ID_RE.match(account_id):
        raise ValueError("account_id must match 'C-<digits>'")
    if isinstance(requested_vnd, bool) or not isinstance(requested_vnd, int):
        raise ValueError("requested_vnd must be an integer")
    if not (0 < requested_vnd <= MAX_REQUESTED_VND):
        raise ValueError(f"requested_vnd must be in 1..{MAX_REQUESTED_VND}")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        raise ValueError("reason must be 1..500 non-whitespace characters")
    if not isinstance(idempotency_key, str) or not (8 <= len(idempotency_key) <= 80):
        raise ValueError("idempotency_key must be 8..80 characters")


def derive_request_id(idempotency_key: str) -> str:
    """Derive deterministic 10-digit request ID 'R-<10digits>' outside seed range R-1..R-99999."""
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    num = 1_000_000_000 + int(digest[:12], 16) % 9_000_000_000
    return f"R-{num}"


@mcp.tool()
def create_credit_request(
    account_id: str,
    requested_vnd: int,
    reason: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Create an idempotent credit limit increase request in erp.credit_requests.

    When to use: submitting a new credit limit request after human approval.
    Params:
      - account_id: customer ID (e.g. 'C-1001').
      - requested_vnd: requested credit limit in VND (1..5,000,000,000).
      - reason: justification text (1..500 chars).
      - idempotency_key: unique key (8..80 chars) preventing duplicate inserts on replay.
    Allowed roles: analyst, admin.
    """
    require_tool("create_credit_request")
    validate_credit_request_args(account_id, requested_vnd, reason, idempotency_key)
    req_id = derive_request_id(idempotency_key)

    with _connect_pg() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM crm.accounts WHERE id = %s", (account_id,))
            if cur.fetchone() is None:
                raise ValueError(f"Unknown account_id: {account_id}")

            cur.execute(
                """
                INSERT INTO erp.credit_requests
                    (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
                VALUES (%s, %s, %s, %s, 'submitted', %s, NOW())
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id, status
                """,
                (req_id, account_id, requested_vnd, reason.strip(), idempotency_key),
            )
            inserted = cur.fetchone()
            if inserted is not None:
                conn.commit()
                return {
                    "request_id": inserted[0],
                    "status": inserted[1],
                    "created": True,
                    "idempotent_replay": False,
                }

            cur.execute(
                "SELECT id, status FROM erp.credit_requests WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            existing = cur.fetchone()
            conn.commit()
            if existing is None:
                raise RuntimeError("Idempotent conflict occurred but existing row not found")
            return {
                "request_id": existing[0],
                "status": existing[1],
                "created": False,
                "idempotent_replay": True,
            }


@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@mcp.custom_route("/metrics", methods=["GET"])
async def metrics(_request: Request) -> Response:
    return Response(
        content=prometheus_client.generate_latest(),
        media_type=prometheus_client.CONTENT_TYPE_LATEST,
    )


app = JWTContextMiddleware(mcp.streamable_http_app(host="0.0.0.0", stateless_http=True))

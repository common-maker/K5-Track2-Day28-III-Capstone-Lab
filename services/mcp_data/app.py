"""MCP data server: read-only CRM/ERP Postgres queries and Gold/lineage pipeline API."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import httpx
import prometheus_client
import psycopg
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP

from services.common.mcp_auth import JWTContextMiddleware, require_tool
from services.common.schemas import ACCOUNT_FACT_KEYS

CONFIRMED_ORDER_STATUSES = ("confirmed", "paid")

mcp = FastMCP("mcp-data")


def _pipeline_url() -> str:
    return os.environ.get("PIPELINE_URL", "http://pipeline:8000").rstrip("/")


def _pipeline_headers() -> dict[str, str]:
    token = os.environ.get("PIPELINE_TOKEN", "")
    return {"Authorization": f"Bearer {token}"} if token else {}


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


def _serialize_row(columns: list[str], row: tuple[Any, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for col, val in zip(columns, row):
        out[col] = val.isoformat() if isinstance(val, datetime) else val
    return out


def shape_account_fact(fact: dict[str, Any]) -> dict[str, Any]:
    """Return a dict with keys ordered strictly by ACCOUNT_FACT_KEYS, preserving gold_version."""
    return {key: fact.get(key) for key in ACCOUNT_FACT_KEYS}


def _pipeline_get(path: str, params: dict[str, Any] | None = None) -> httpx.Response:
    return httpx.get(
        f"{_pipeline_url()}{path}",
        headers=_pipeline_headers(),
        params=params,
        timeout=10.0,
    )


@mcp.tool()
def describe_dataset(name: str | None = None) -> dict[str, Any]:
    """Describe available Lakehouse tables and published Gold version.

    When to use: inspecting dataset schema, row counts, or current published Gold version.
    Params:
      - name: optional table name filter (e.g. 'gold/account_facts').
    Allowed roles: viewer, analyst, admin, research.
    """
    require_tool("describe_dataset")
    tables_resp = _pipeline_get("/tables")
    tables_resp.raise_for_status()
    tables = tables_resp.json()

    pub_resp = _pipeline_get("/publication")
    pub_resp.raise_for_status()
    pub = pub_resp.json()
    gold_version = pub.get("gold_version")

    if name is not None:
        if name not in tables:
            raise ValueError(f"Unknown dataset table: {name}")
        return {"gold_version": gold_version, "tables": {name: tables[name]}}
    return {"gold_version": gold_version, "tables": tables}


@mcp.tool()
def read_crm(
    account_id: str | None = None,
    region: str | None = None,
    segment: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Read customer accounts from crm.accounts (read-only).

    When to use: looking up account metadata, credit_vnd, region, segment, or status.
    Params:
      - account_id: optional exact account ID (e.g. 'C-1001').
      - region: optional region filter.
      - segment: optional segment filter ('sme', 'mid', 'enterprise').
      - limit: max rows to return (1..200, default 50).
    Allowed roles: viewer, analyst, admin.
    """
    require_tool("read_crm")
    if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 200):
        raise ValueError("limit must be between 1 and 200")

    clauses: list[str] = []
    params: list[Any] = []
    if account_id is not None:
        clauses.append("id = %s")
        params.append(account_id)
    if region is not None:
        clauses.append("region = %s")
        params.append(region)
    if segment is not None:
        clauses.append("segment = %s")
        params.append(segment)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT id, display_name, region, segment, status, credit_vnd, updated_at "
        f"FROM crm.accounts {where} ORDER BY id LIMIT %s"
    )
    params.append(limit)

    with _connect_pg() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            cols = [desc[0] for desc in cur.description]
            return [_serialize_row(cols, row) for row in cur.fetchall()]


@mcp.tool()
def read_erp(
    account_id: str | None = None,
    kind: str = "orders",
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Read ERP orders or credit requests from Postgres (read-only).

    When to use: checking order history or existing credit_requests for an account.
    Note: confirmed_total_vnd sums orders with status IN ('confirmed', 'paid').
    Params:
      - account_id: optional account ID filter.
      - kind: 'orders' or 'credit_requests' (default 'orders').
      - status: optional status filter.
      - limit: max rows to return (1..200, default 50).
    Allowed roles: analyst, admin.
    """
    require_tool("read_erp")
    if kind not in ("orders", "credit_requests"):
        raise ValueError("kind must be 'orders' or 'credit_requests'")
    if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 200):
        raise ValueError("limit must be between 1 and 200")

    clauses: list[str] = []
    params: list[Any] = []
    if account_id is not None:
        clauses.append("account_id = %s")
        params.append(account_id)
    if status is not None:
        clauses.append("status = %s")
        params.append(status)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    if kind == "orders":
        sql = (
            "SELECT id, account_id, amount_vnd, status, updated_at "
            f"FROM erp.orders {where} ORDER BY updated_at DESC, id LIMIT %s"
        )
    else:
        sql = (
            "SELECT id, account_id, requested_vnd, reason, status, idempotency_key, updated_at "
            f"FROM erp.credit_requests {where} ORDER BY updated_at DESC, id LIMIT %s"
        )
    params.append(limit)

    with _connect_pg() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            cols = [desc[0] for desc in cur.description]
            return [_serialize_row(cols, row) for row in cur.fetchall()]


@mcp.tool()
def query_gold(
    view: str = "account_facts",
    account_id: str | None = None,
) -> dict[str, Any]:
    """Query published Gold metrics from the pipeline API.

    When to use: getting authoritative account_facts (with confirmed_total_vnd over confirmed+paid orders)
    or region_summary, always stamped with gold_version.
    Params:
      - view: 'account_facts' or 'region_summary'.
      - account_id: required when view='account_facts'.
    Allowed roles: viewer, analyst, admin.
    """
    require_tool("query_gold")
    if view == "account_facts":
        if not account_id:
            raise ValueError("account_id is required for view='account_facts'")
        resp = _pipeline_get(f"/facts/{account_id}")
        if resp.status_code == 404:
            raise ValueError(f"Account {account_id!r} not found in Gold")
        resp.raise_for_status()
        return shape_account_fact(resp.json())

    if view == "region_summary":
        resp = _pipeline_get("/gold/region_summary")
        resp.raise_for_status()
        data = resp.json()
        return {"gold_version": data.get("gold_version"), "rows": data.get("rows", [])}

    raise ValueError("view must be 'account_facts' or 'region_summary'")


@mcp.tool()
def get_lineage(limit: int = 20) -> list[dict[str, Any]]:
    """Retrieve recent OpenLineage pipeline events.

    When to use: auditing data pipeline runs, step status, and output row counts.
    Params:
      - limit: max events to return (1..100, default 20).
    Allowed roles: viewer, analyst, admin.
    """
    require_tool("get_lineage")
    if not isinstance(limit, int) or isinstance(limit, bool) or not (1 <= limit <= 100):
        raise ValueError("limit must be between 1 and 100")
    resp = _pipeline_get("/lineage/events", params={"limit": limit})
    resp.raise_for_status()
    return list(resp.json())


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

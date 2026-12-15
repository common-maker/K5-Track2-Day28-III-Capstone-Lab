"""MCP knowledge server: Qdrant semantic search and document retrieval with role filtering."""

from __future__ import annotations

import os
from typing import Any

import httpx
import prometheus_client
from qdrant_client import QdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP

from services.common.auth import allowed_doc_roles
from services.common.mcp_auth import JWTContextMiddleware, require_tool

DOCS_COLLECTION = "docs"

mcp = FastMCP("mcp-knowledge")


def _litellm_url() -> str:
    return os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")


def _get_qdrant_client() -> QdrantClient:
    return QdrantClient(
        url=os.environ.get("QDRANT_URL", "http://qdrant:6333"),
        api_key=os.environ.get("QDRANT_API_KEY") or None,
        timeout=10,
    )


def _embed_query(text: str) -> list[float]:
    key = os.environ.get("MCP_KNOWLEDGE_LLM_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    resp = httpx.post(
        f"{_litellm_url()}/v1/embeddings",
        headers=headers,
        json={"model": "embed", "input": text},
        timeout=15.0,
    )
    resp.raise_for_status()
    return list(resp.json()["data"][0]["embedding"])


def build_qdrant_filter(role: str, category: str | None) -> Filter:
    """Build a Qdrant Filter enforcing min_role in allowed_doc_roles(role) and optional category."""
    must: list[FieldCondition] = [
        FieldCondition(key="min_role", match=MatchAny(any=list(allowed_doc_roles(role))))
    ]
    if category is not None:
        must.append(FieldCondition(key="category", match=MatchValue(value=category)))
    return Filter(must=must)


@mcp.tool()
def search_documents(
    query: str,
    top_k: int = 5,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Search Vietnamese policy documents in Qdrant filtered by caller role.

    When to use: answering policy questions (credit limits, upgrade eligibility, approval, ops).
    Params:
      - query: natural-language search query.
      - top_k: number of hits to return (1..20, default 5).
      - category: optional category filter (credit|order|data|ops|privacy|agent|vendor).
    Allowed roles: viewer, analyst, admin, research.
    """
    claims = require_tool("search_documents")
    role = str(claims.get("role", ""))
    if not query or not query.strip():
        raise ValueError("query must be non-empty")
    if not isinstance(top_k, int) or isinstance(top_k, bool) or not (1 <= top_k <= 20):
        raise ValueError("top_k must be between 1 and 20")

    vector = _embed_query(query.strip())
    qdrant = _get_qdrant_client()
    result = qdrant.query_points(
        collection_name=DOCS_COLLECTION,
        query=vector,
        query_filter=build_qdrant_filter(role, category),
        limit=top_k,
        with_payload=True,
    )
    hits: list[dict[str, Any]] = []
    for pt in result.points:
        payload = pt.payload or {}
        hits.append(
            {
                "id": payload.get("id", pt.id),
                "title": payload.get("title", ""),
                "category": payload.get("category", ""),
                "min_role": payload.get("min_role", ""),
                "score": pt.score,
                "content": payload.get("content", ""),
            }
        )
    return hits


@mcp.tool()
def get_document(doc_id: str) -> dict[str, Any]:
    """Fetch a single policy document by ID if caller's role is permitted.

    When to use: reading the full text of a cited document (e.g. 'DOC-CREDIT-01').
    Params:
      - doc_id: document identifier.
    Allowed roles: viewer, analyst, admin, research.
    """
    claims = require_tool("get_document")
    role = str(claims.get("role", ""))
    if not doc_id or not doc_id.strip():
        raise ValueError("doc_id must be non-empty")

    qdrant = _get_qdrant_client()
    points, _ = qdrant.scroll(
        collection_name=DOCS_COLLECTION,
        scroll_filter=Filter(must=[FieldCondition(key="id", match=MatchValue(value=doc_id.strip()))]),
        limit=1,
        with_payload=True,
    )
    if not points:
        return {"error": "not found", "doc_id": doc_id}

    payload = points[0].payload or {}
    if payload.get("min_role") not in allowed_doc_roles(role):
        return {"error": "not found", "doc_id": doc_id}

    return {
        "id": payload.get("id", points[0].id),
        "title": payload.get("title", ""),
        "category": payload.get("category", ""),
        "min_role": payload.get("min_role", ""),
        "content": payload.get("content", ""),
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

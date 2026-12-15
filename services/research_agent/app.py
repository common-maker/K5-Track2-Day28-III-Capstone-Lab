"""A2A research-agent: policy research via mcp-knowledge and LiteLLM."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

import httpx
import prometheus_client
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    add_a2a_routes_to_fastapi,
    create_agent_card_routes,
    create_jsonrpc_routes,
)
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types.a2a_pb2 import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Part,
    Task,
    TaskState,
    TaskStatus,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from google.protobuf.struct_pb2 import Struct, Value
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from services.common.auth import issue_jwt, verify_bearer_token
from services.common.metrics import day28_a2a_tasks_total

TASK_TIMEOUT_SECONDS = 60.0

_CITATION_RE = re.compile(r"\[(DOC-[A-Za-z0-9_-]+)\]")

_SYSTEM_PROMPT = (
    "Bạn là trợ lý nghiên cứu chính sách nội bộ. "
    "Chỉ sử dụng thông tin trong các tài liệu được cung cấp (hits). "
    "Trả lời bằng tiếng Việt trong tối đa 5 câu, ngắn gọn và chính xác. "
    "Mỗi thông tin phải trích dẫn mã tài liệu dạng [DOC-...]. "
    "Nếu tài liệu không đủ thông tin, hãy nêu rõ."
)


def extract_citations(text: str) -> list[str]:
    """Return unique [DOC-...] citation IDs from text, preserving first-seen order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for doc_id in _CITATION_RE.findall(text):
        if doc_id not in seen:
            seen.add(doc_id)
            ordered.append(doc_id)
    return ordered


def _mcp_knowledge_url() -> str:
    return os.environ.get("MCP_KNOWLEDGE_URL", "http://mcp-knowledge:8000/mcp")


def _litellm_url() -> str:
    return os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")


def _parse_mcp_hits(result: Any) -> list[dict[str, Any]]:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and isinstance(structured.get("result"), list):
        return list(structured["result"])
    if isinstance(structured, list):
        return list(structured)

    hits: list[dict[str, Any]] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if not text:
            continue
        parsed = json.loads(text)
        if isinstance(parsed, list):
            hits.extend(parsed)
        elif isinstance(parsed, dict):
            hits.append(parsed)
    return hits


async def search_knowledge(query: str, jwt_token: str, top_k: int = 4) -> list[dict[str, Any]]:
    """Call mcp-knowledge search_documents over Streamable HTTP with a short-lived JWT."""
    headers = {"Authorization": f"Bearer {jwt_token}"}
    async with httpx.AsyncClient(headers=headers, timeout=20.0) as http_client:
        async with streamable_http_client(_mcp_knowledge_url(), http_client=http_client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "search_documents",
                    {"query": query, "top_k": top_k},
                )
    if getattr(result, "isError", False):
        raise RuntimeError("mcp-knowledge search_documents returned error")
    return _parse_mcp_hits(result)


async def synthesize_answer(question: str, hits: list[dict[str, Any]]) -> str:
    """Synthesize a Vietnamese policy answer from search hits via LiteLLM alias 'llm'."""
    key = os.environ.get("RESEARCH_AGENT_LLM_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    context_lines = [
        f"[{h.get('id', 'DOC-UNKNOWN')}] {h.get('title', '')}: {h.get('content', '')}"
        for h in hits
    ]
    user_content = f"Câu hỏi: {question}\n\nTài liệu:\n" + "\n".join(context_lines)
    payload = {
        "model": "llm",
        "temperature": 0,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{_litellm_url()}/v1/chat/completions",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
    answer = str(data["choices"][0]["message"]["content"]).strip()
    ids = list(dict.fromkeys(str(h["id"]) for h in hits if h.get("id")))
    if not ids:
        return "Không tìm thấy tài liệu phù hợp."
    if not set(extract_citations(answer)).issubset(ids):
        answer = "Chưa xác minh được trích dẫn trong câu trả lời."
    if not extract_citations(answer):
        answer += "\nTài liệu truy xuất: " + " ".join(f"[{doc}]" for doc in ids)
    return answer


def _extract_question(context: RequestContext) -> str:
    text = context.get_user_input() if hasattr(context, "get_user_input") else ""
    if text and text.strip():
        return text.strip()
    if context.message is not None:
        parts = [p.text for p in context.message.parts if getattr(p, "text", "")]
        joined = " ".join(parts).strip()
        if joined:
            return joined
    raise ValueError("empty question")


class ResearchAgentExecutor(AgentExecutor):
    """A2A AgentExecutor implementing policy research over mcp-knowledge + LiteLLM."""

    async def _run_research(self, context: RequestContext, updater: TaskUpdater) -> None:
        question = _extract_question(context)
        await updater.start_work(updater.new_agent_message([Part(text="Đang tìm tài liệu")]))

        secret = os.environ.get("JWT_SECRET", "")
        token = issue_jwt("research-agent", "research", secret=secret, ttl_seconds=120)
        hits = await search_knowledge(question, token, top_k=4)

        await updater.update_status(
            TaskState.TASK_STATE_WORKING,
            message=updater.new_agent_message([Part(text=f"Tìm thấy {len(hits)} tài liệu")]),
        )

        answer = await synthesize_answer(question, hits)
        doc_ids = [str(h["id"]) for h in hits if h.get("id")]

        await updater.add_artifact([Part(text=answer)], name="answer")
        sources_struct = Struct()
        sources_struct.update({"sources": doc_ids})
        await updater.add_artifact([Part(data=Value(struct_value=sources_struct))], name="sources")
        await updater.complete()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if not context.current_task:
            await event_queue.enqueue_event(
                Task(
                    id=context.task_id,
                    context_id=context.context_id,
                    status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                )
            )
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        try:
            await asyncio.wait_for(
                self._run_research(context, updater),
                timeout=TASK_TIMEOUT_SECONDS,
            )
            day28_a2a_tasks_total.labels(outcome="completed").inc()
        except TimeoutError:
            day28_a2a_tasks_total.labels(outcome="failed").inc()
            await updater.failed(
                updater.new_agent_message(
                    [Part(text=f"Task timeout after {TASK_TIMEOUT_SECONDS}s")]
                )
            )
        except Exception as exc:
            day28_a2a_tasks_total.labels(outcome="failed").inc()
            short_msg = f"{type(exc).__name__}: {str(exc)[:160]}"
            await updater.failed(updater.new_agent_message([Part(text=short_msg)]))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()


def _build_agent_card() -> AgentCard:
    public_url = os.environ.get("A2A_PUBLIC_URL", "http://research-agent:8000")
    return AgentCard(
        name="research-agent",
        description="Vietnamese internal policy research agent backed by mcp-knowledge.",
        version="1.0.0",
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        supported_interfaces=[
            AgentInterface(
                url=public_url,
                protocol_binding="JSONRPC",
                protocol_version="0.3",
            )
        ],
        skills=[
            AgentSkill(
                id="policy-research",
                name="Policy Research",
                description="Search Vietnamese policy documents and synthesize cited answers.",
                tags=["policy", "rag", "vietnamese"],
            )
        ],
        capabilities=AgentCapabilities(streaming=False),
    )


def create_app() -> FastAPI:
    """Create the FastAPI application with public card/health/metrics and bearer-protected POST /."""
    fastapi_app = FastAPI(title="research-agent")

    @fastapi_app.middleware("http")
    async def bearer_auth_middleware(request: Request, call_next):
        if request.method == "POST":
            expected = os.environ.get("A2A_TOKEN", "")
            try:
                verify_bearer_token(request.headers.get("authorization"), expected)
            except PermissionError:
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    @fastapi_app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @fastapi_app.get("/metrics")
    async def metrics() -> Response:
        return Response(
            content=prometheus_client.generate_latest(),
            media_type=prometheus_client.CONTENT_TYPE_LATEST,
        )

    agent_card = _build_agent_card()
    request_handler = DefaultRequestHandler(
        agent_executor=ResearchAgentExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    add_a2a_routes_to_fastapi(
        fastapi_app,
        agent_card_routes=create_agent_card_routes(agent_card),
        jsonrpc_routes=create_jsonrpc_routes(
            request_handler,
            rpc_url="/",
            enable_v0_3_compat=True,
        ),
    )
    return fastapi_app


app = create_app()

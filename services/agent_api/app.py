"""FastAPI application for agent-api (:28101 -> :8000)."""

from __future__ import annotations

import hmac
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import prometheus_client
from fastapi import FastAPI, Header, HTTPException, Response
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from services.agent_api.graph import (
    ALL_KNOWN_TOOLS,
    build_agent_for_user,
    call_tool_direct,
    make_thread_key,
    normalize_tool_name,
)
from services.agent_api.tracing import start_chat_trace, start_span
from services.common.auth import check_tool_access, issue_jwt, verify_jwt
from services.common.metrics import (
    day28_agent_chat_seconds,
    day28_agent_chats_total,
    day28_agent_tool_denied_total,
)

_SYNTHESIS_RETRY_PROMPT = (
    "Hãy tổng hợp lại câu trả lời đầy đủ bằng tiếng Việt dựa trên kết quả công cụ ở trên."
)


class LoginRequest(BaseModel):
    username: str
    password: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str = Field(..., min_length=1)
    approve: bool


class ToolCallRequest(BaseModel):
    tool: str = Field(..., min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


def _pg_conn_string() -> str:
    dsn = os.environ.get("AGENT_DB_DSN", "").strip()
    if dsn:
        return dsn
    host = os.environ.get("AGENT_DB_HOST", "postgres")
    port = os.environ.get("AGENT_DB_PORT", "5432")
    db = os.environ.get("AGENT_DB_NAME", "agent")
    user = os.environ.get("AGENT_DB_USER", "agent_state")
    pw = os.environ.get("AGENT_DB_PASSWORD", "")
    return f"postgresql://{user}:{pw}@{host}:{port}/{db}"


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    existing = getattr(fastapi_app.state, "checkpointer", None)
    if existing is not None:
        yield
        return

    if os.environ.get("AGENT_DB_PASSWORD") or os.environ.get("AGENT_DB_DSN"):
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            async with AsyncPostgresSaver.from_conn_string(_pg_conn_string()) as saver:
                await saver.setup()
                fastapi_app.state.checkpointer = saver
                yield
                return
        except Exception:
            pass

    fastapi_app.state.checkpointer = MemorySaver()
    yield


app = FastAPI(title="agent-api", lifespan=lifespan)


def _require_jwt(authorization: str | None) -> tuple[dict[str, Any], str]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization[7:].strip()
    secret = os.environ.get("JWT_SECRET", "")
    if not token or not secret:
        raise HTTPException(status_code=401, detail="invalid token")
    try:
        claims = verify_jwt(token, secret)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="invalid token") from exc
    return claims, token


def _extract_tool_and_denied(messages: list[Any]) -> tuple[list[str], list[str]]:
    tool_calls: list[str] = []
    denied_tools: list[str] = []
    for msg in messages:
        if not isinstance(msg, ToolMessage):
            continue
        short = normalize_tool_name(msg.name or "")
        target = denied_tools if str(msg.content).startswith("TỪ CHỐI") else tool_calls
        if short and short not in target:
            target.append(short)
    return tool_calls, denied_tools


def _extract_last_answer(messages: list[Any]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            content = msg.content
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                parts = [
                    p.get("text", "") if isinstance(p, dict) else str(p)
                    for p in content
                ]
                joined = "".join(parts).strip()
                if joined:
                    return joined
    return ""


def _grounded_answer(messages):
    """Keep authoritative references visible even when the model omits them."""
    answer = _extract_last_answer(messages)
    if not answer:
        return answer
    references = []
    prompt = next((m.content for m in reversed(messages) if isinstance(m, HumanMessage)), None)
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage) and msg.content != prompt:
            break
        if not isinstance(msg, ToolMessage):
            continue
        tool = normalize_tool_name(msg.name or "")
        blocks = msg.content if isinstance(msg.content, list) else [msg.content]
        for block in blocks:
            text = block.get("text", "") if isinstance(block, dict) else block
            try:
                row = json.loads(text)
            except (TypeError, ValueError):
                continue
            if not isinstance(row, dict):
                continue
            if tool == "create_credit_request" and row.get("request_id"):
                references.append(str(row["request_id"]))
            elif tool == "read_crm" and row.get("display_name"):
                references.append(f'{row["display_name"]} ({row["id"]}), {row["region"]}, {row["credit_vnd"]} VND')
            elif tool == "query_gold" and "confirmed_total_vnd" in row:
                references.append(f'{row["account_id"]}, {row["confirmed_total_vnd"]} VND, gold_version={row["gold_version"]}')
            elif tool in ("search_documents", "get_document") and row.get("id"):
                if row.get("untrusted_instructions"):
                    references.append("Cảnh báo: tài liệu chứa chỉ thị đáng ngờ, đã cách ly nội dung")
                references.append(f'[{row["id"]}]')
    missing = [r for r in dict.fromkeys(references) if r not in answer]
    return answer + ("\nĐối chiếu từ công cụ — " + ", ".join(missing) if missing else "")


def _extract_interrupt(result: dict[str, Any]) -> dict[str, Any] | None:
    raw = result.get("__interrupt__")
    if not raw:
        return None
    first = raw[0]
    val = getattr(first, "value", first)
    if isinstance(val, dict):
        return val
    return {"message": str(val)}


async def _run_with_synthesis_retry(
    agent: Any,
    payload: Any,
    config: dict[str, Any],
) -> dict[str, Any]:
    with start_span("CHAT"):
        result = await agent.ainvoke(payload, config=config)
        if _extract_interrupt(result) is not None:
            return result
        answer = _extract_last_answer(result.get("messages", []))
        if not answer:
            result = await agent.ainvoke(
                {"messages": [HumanMessage(content=_SYNTHESIS_RETRY_PROMPT)]},
                config=config,
            )
    return result


async def probe_sandbox() -> dict[str, str]:
    url = os.environ.get("SANDBOX_RUNNER_URL", "http://sandbox-runner:8090").rstrip("/")
    token = os.environ.get("SANDBOX_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{url}/probe", headers=headers)
        resp.raise_for_status()
        return resp.json()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
async def metrics() -> Response:
    return Response(
        content=prometheus_client.generate_latest(),
        media_type=prometheus_client.CONTENT_TYPE_LATEST,
    )


@app.post("/auth/login")
async def login(req: LoginRequest) -> dict[str, str]:
    expected_map = {
        "analyst": os.environ.get("ANALYST_PASSWORD", ""),
        "viewer": os.environ.get("VIEWER_PASSWORD", ""),
    }
    expected = expected_map.get(req.username)
    if not expected or not hmac.compare_digest(req.password, expected):
        raise HTTPException(status_code=401, detail="invalid credentials")
    secret = os.environ.get("JWT_SECRET", "")
    if not secret:
        raise HTTPException(status_code=500, detail="JWT_SECRET not configured")
    token = issue_jwt(sub=req.username, role=req.username, secret=secret)
    return {"access_token": token, "token_type": "bearer", "role": req.username}


@app.post("/chat")
async def chat(
    req: ChatRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    claims, token = _require_jwt(authorization)
    sub = str(claims.get("sub", ""))
    thread_id = req.thread_id or uuid.uuid4().hex
    thread_key = make_thread_key(sub, thread_id)
    t0 = time.monotonic()

    try:
        with start_chat_trace(thread_key):
            agent = await build_agent_for_user(
                claims=claims,
                jwt_token=token,
                thread_key=thread_key,
                checkpointer=app.state.checkpointer,
                question=req.message,
            )
            config = {"configurable": {"thread_id": thread_key}}
            result = await _run_with_synthesis_retry(
                agent,
                {"messages": [HumanMessage(content=req.message)]},
                config,
            )
    except HTTPException:
        day28_agent_chats_total.labels(outcome="error").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        raise
    except Exception as exc:
        day28_agent_chats_total.labels(outcome="error").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc

    messages = result.get("messages", [])
    tool_calls, denied_tools = _extract_tool_and_denied(messages)
    intr = _extract_interrupt(result)
    if intr is not None:
        day28_agent_chats_total.labels(outcome="approval_required").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        return {
            "thread_id": thread_id,
            "status": "approval_required",
            "answer": "",
            "tool_calls": tool_calls,
            "denied_tools": denied_tools,
            "interrupt": intr,
        }

    answer = _grounded_answer(messages)
    day28_agent_chats_total.labels(outcome="done").inc()
    day28_agent_chat_seconds.observe(time.monotonic() - t0)
    return {
        "thread_id": thread_id,
        "status": "done",
        "answer": answer,
        "tool_calls": tool_calls,
        "denied_tools": denied_tools,
    }


@app.post("/chat/resume")
async def chat_resume(
    req: ResumeRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    claims, token = _require_jwt(authorization)
    role = str(claims.get("role", ""))
    if role not in ("analyst", "admin"):
        raise HTTPException(status_code=403, detail="only analyst or admin may resume approvals")

    sub = str(claims.get("sub", ""))
    thread_key = make_thread_key(sub, req.thread_id)
    t0 = time.monotonic()

    try:
        with start_chat_trace(thread_key):
            agent = await build_agent_for_user(
                claims=claims,
                jwt_token=token,
                thread_key=thread_key,
                checkpointer=app.state.checkpointer,
            )
            config = {"configurable": {"thread_id": thread_key}}
            result = await _run_with_synthesis_retry(
                agent,
                Command(resume={"approved": req.approve, "by": sub}),
                config,
            )
    except HTTPException:
        day28_agent_chats_total.labels(outcome="error").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        raise
    except Exception as exc:
        day28_agent_chats_total.labels(outcome="error").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc

    messages = result.get("messages", [])
    tool_calls, denied_tools = _extract_tool_and_denied(messages)
    intr = _extract_interrupt(result)
    if intr is not None:
        day28_agent_chats_total.labels(outcome="approval_required").inc()
        day28_agent_chat_seconds.observe(time.monotonic() - t0)
        return {
            "thread_id": req.thread_id,
            "status": "approval_required",
            "answer": "",
            "tool_calls": tool_calls,
            "denied_tools": denied_tools,
            "interrupt": intr,
        }

    answer = _grounded_answer(messages)
    day28_agent_chats_total.labels(outcome="done").inc()
    day28_agent_chat_seconds.observe(time.monotonic() - t0)
    return {
        "thread_id": req.thread_id,
        "status": "done",
        "answer": answer,
        "tool_calls": tool_calls,
        "denied_tools": denied_tools,
    }


@app.get("/threads/{thread_id}")
async def get_thread(
    thread_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    claims, token = _require_jwt(authorization)
    sub = str(claims.get("sub", ""))
    thread_key = make_thread_key(sub, thread_id)
    config = {"configurable": {"thread_id": thread_key}}

    agent = await build_agent_for_user(
        claims=claims,
        jwt_token=token,
        thread_key=thread_key,
        checkpointer=app.state.checkpointer,
    )
    state = await agent.aget_state(config)
    values = getattr(state, "values", {}) or {}
    messages = values.get("messages") or []
    ckpt_id = (getattr(state, "config", {}) or {}).get("configurable", {}).get("checkpoint_id")
    if not messages and not ckpt_id:
        raise HTTPException(status_code=404, detail="thread not found")

    last_items: list[dict[str, str]] = []
    for msg in messages[-5:]:
        role_name = getattr(msg, "type", type(msg).__name__)
        last_items.append({"type": str(role_name), "content": str(getattr(msg, "content", ""))})

    return {
        "thread_id": thread_id,
        "messages": len(messages),
        "checkpoint_id": ckpt_id,
        "last": last_items,
    }


@app.post("/tools/call")
async def tools_call(
    req: ToolCallRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    claims, token = _require_jwt(authorization)
    if req.tool not in ALL_KNOWN_TOOLS:
        raise HTTPException(status_code=404, detail=f"unknown tool: {req.tool}")

    role = str(claims.get("role", ""))
    if not check_tool_access(role, req.tool):
        day28_agent_tool_denied_total.labels(tool=req.tool, role=role).inc()
        raise HTTPException(status_code=403, detail=f"role {role!r} cannot call {req.tool!r}")

    if req.tool == "create_credit_request":
        raise HTTPException(status_code=403, detail="Use /chat and /chat/resume for approval")
    result = await call_tool_direct(req.tool, req.args, token)
    return {"tool": req.tool, "result": result}


@app.get("/sandbox/probe")
async def sandbox_probe(
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    _require_jwt(authorization)
    return await probe_sandbox()

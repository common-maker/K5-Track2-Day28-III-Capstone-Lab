"""LangChain create_agent graph, MCP tool loading, RBAC stubs, HITL wrapper, and helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from typing import Any, Awaitable, Callable

import httpx
from langchain.agents import create_agent
from langchain_core.tools import BaseTool, StructuredTool, tool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langgraph.types import interrupt

from services.agent_api.prompt import SYSTEM_PROMPT
from services.agent_api.tracing import get_current_traceparent, start_span
from services.common.auth import check_tool_access
from services.common.metrics import day28_agent_tool_denied_total

MAX_REQUESTED_VND = 5_000_000_000
_ACCOUNT_ID_RE = re.compile(r"^C-\d+$")

ALL_KNOWN_TOOLS: tuple[str, ...] = (
    "describe_dataset",
    "read_crm",
    "read_erp",
    "query_gold",
    "get_lineage",
    "search_documents",
    "get_document",
    "create_credit_request",
    "run_python",
    "ask_research_agent",
)

MCP_DATA_TOOLS = frozenset({"describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"})
MCP_KNOWLEDGE_TOOLS = frozenset({"search_documents", "get_document"})
MCP_ACTIONS_TOOLS = frozenset({"create_credit_request"})


def make_thread_key(sub: str, thread_id: str) -> str:
    """Return user-scoped thread key '<sub>:<thread_id>'."""
    return f"{sub}:{thread_id}"


def make_idempotency_key(
    thread_key: str,
    account_id: str,
    requested_vnd: int,
    reason: str,
) -> str:
    """Compute deterministic 32-char hex idempotency key from intent."""
    payload = f"{thread_key}|{account_id}|{requested_vnd}|{reason.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def validate_hitl_credit_args(
    account_id: str,
    requested_vnd: int,
    reason: str,
) -> str | None:
    """Validate credit request args before HITL interrupt; return error text or None."""
    if not isinstance(account_id, str) or not _ACCOUNT_ID_RE.match(account_id):
        return "THAM SỐ KHÔNG HỢP LỆ: account_id phải có dạng 'C-<số>' (ví dụ 'C-1001')."
    if isinstance(requested_vnd, bool) or not isinstance(requested_vnd, int):
        return "THAM SỐ KHÔNG HỢP LỆ: requested_vnd phải là số nguyên VND."
    if not (0 < requested_vnd <= MAX_REQUESTED_VND):
        return f"THAM SỐ KHÔNG HỢP LỆ: requested_vnd phải trong khoảng 1..{MAX_REQUESTED_VND}."
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        return "THAM SỐ KHÔNG HỢP LỆ: reason phải là chuỗi không rỗng (tối đa 500 ký tự)."
    return None


def normalize_tool_name(name: str) -> str:
    """Normalize prefixed MCP tool names (e.g. 'mcp_data-read_crm', 'mcp_data__query_gold') to short names."""
    if "__" in name:
        return name.rsplit("__", 1)[-1]
    if "-" in name and (name.startswith("mcp_") or name.startswith("mcp-")):
        return name.split("-", 1)[-1]
    return name


def get_mcp_connections(
    jwt_token: str,
    mcp_route: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Build Streamable HTTP MCP connection config for MCP_ROUTE='litellm' or 'direct'."""
    route = (mcp_route or os.environ.get("MCP_ROUTE", "litellm")).strip().lower()
    bearer = f"Bearer {jwt_token}"
    if route == "direct":
        return {
            "mcp_data": {
                "transport": "streamable_http",
                "url": os.environ.get("MCP_DATA_URL", "http://mcp-data:8000/mcp"),
                "headers": {"Authorization": bearer},
            },
            "mcp_knowledge": {
                "transport": "streamable_http",
                "url": os.environ.get("MCP_KNOWLEDGE_URL", "http://mcp-knowledge:8000/mcp"),
                "headers": {"Authorization": bearer},
            },
            "mcp_actions": {
                "transport": "streamable_http",
                "url": os.environ.get("MCP_ACTIONS_URL", "http://mcp-actions:8000/mcp"),
                "headers": {"Authorization": bearer},
            },
        }
    return {
        "litellm": {
            "transport": "streamable_http",
            "url": os.environ.get("LITELLM_MCP_URL", "http://litellm:4000/mcp"),
            "headers": {
                "Authorization": "Bearer " + os.environ["AGENT_API_LLM_KEY"],
                "x-mcp-mcp_data-authorization": bearer,
                "x-mcp-mcp_knowledge-authorization": bearer,
                "x-mcp-mcp_actions-authorization": bearer,
            },
        }
    }


class ToolListCache:
    """Role-keyed TTL cache for discovered MCP tool lists."""

    def __init__(
        self,
        ttl_seconds: float = 300.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._entries: dict[str, tuple[float, list[Any]]] = {}

    def get(self, role: str) -> list[Any] | None:
        entry = self._entries.get(role)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            self._entries.pop(role, None)
            return None
        return list(value)

    def set(self, role: str, tools: list[Any]) -> None:
        now = self._clock()
        self._entries = {k: v for k, v in self._entries.items() if v[0] > now}
        self._entries[role] = (self._clock() + self.ttl_seconds, list(tools))

    def clear(self) -> None:
        self._entries.clear()


_TOOL_CACHE = ToolListCache(ttl_seconds=300.0)


def make_denied_tool_stub(tool_name: str, role: str) -> BaseTool:
    """Create a stub tool that increments day28_agent_tool_denied_total and returns 'TỪ CHỐI: ...'."""

    async def _denied(**_kwargs: Any) -> str:
        with start_span(f"tool:denied:{tool_name}"):
            day28_agent_tool_denied_total.labels(tool=tool_name, role=role).inc()
        return f"TỪ CHỐI: vai trò '{role}' không có quyền gọi công cụ '{tool_name}'."

    return StructuredTool.from_function(
        coroutine=_denied,
        name=tool_name,
        description=f"Công cụ bị hạn chế quyền cho vai trò {role}.",
    )


def wrap_create_credit_request(
    raw_tool_fn: Callable[..., Awaitable[Any]],
    thread_key: str,
) -> BaseTool:
    """Wrap create_credit_request with arg validation, LangGraph HITL interrupt, and idempotency key."""

    async def _create_credit_request_hitl(
        account_id: str,
        requested_vnd: int,
        reason: str,
    ) -> Any:
        err = validate_hitl_credit_args(account_id, requested_vnd, reason)
        if err is not None:
            return err

        decision = interrupt(
            {
                "action": "create_credit_request",
                "account_id": account_id,
                "requested_vnd": requested_vnd,
                "reason": reason.strip(),
                "message": (
                    f"Yêu cầu phê duyệt tăng hạn mức tín dụng cho {account_id} "
                    f"lên {requested_vnd:,} VND. Lý do: {reason.strip()}"
                ),
            }
        )
        if isinstance(decision, dict) and decision.get("approved"):
            idem_key = make_idempotency_key(thread_key, account_id, requested_vnd, reason)
            with start_span("tool:create_credit_request", {"account_id": account_id}):
                return await raw_tool_fn(
                    account_id=account_id,
                    requested_vnd=requested_vnd,
                    reason=reason.strip(),
                    idempotency_key=idem_key,
                )
        with start_span("approval:rejected"):
            return "Người duyệt đã từ chối yêu cầu tạo hạn mức tín dụng. Không có thay đổi nào được ghi."

    return StructuredTool.from_function(
        coroutine=_create_credit_request_hitl,
        name="create_credit_request",
        description=(
            "Tạo yêu cầu nâng hạn mức tín dụng (cần người duyệt trước khi ghi ERP). "
            "Tham số: account_id (C-xxxx), requested_vnd (1..5,000,000,000), reason (lý do)."
        ),
    )


async def call_sandbox_run(code: str) -> dict[str, Any]:
    """Execute Python code in hardened sandbox-runner."""
    url = os.environ.get("SANDBOX_RUNNER_URL", "http://sandbox-runner:8090").rstrip("/")
    token = os.environ.get("SANDBOX_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with start_span("tool:run_python"):
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(f"{url}/run", headers=headers, json={"code": code})
            resp.raise_for_status()
            return resp.json()


async def call_research_agent(question: str) -> dict[str, Any]:
    """Call A2A research-agent via JSON-RPC message/send."""
    url = os.environ.get("RESEARCH_AGENT_URL", "http://research-agent:8000").rstrip("/")
    token = os.environ.get("A2A_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/send",
        "params": {
            "message": {
                "messageId": f"msg-{uuid.uuid4().hex[:12]}",
                "role": "user",
                "parts": [{"kind": "text", "text": question}],
            }
        },
    }
    with start_span("tool:ask_research_agent"):
        async with httpx.AsyncClient(timeout=65.0) as client:
            resp = await client.post(f"{url}/", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

    result = data.get("result", {})
    status = result.get("status", {})
    if status.get("state") != "completed":
        msg_parts = status.get("message", {}).get("parts", [])
        err_text = msg_parts[0].get("text", "research-agent failed") if msg_parts else "research-agent failed"
        return {"status": "failed", "error": err_text}

    artifacts = {a.get("name"): a for a in result.get("artifacts", [])}
    answer = ""
    sources: list[str] = []
    if "answer" in artifacts and artifacts["answer"].get("parts"):
        answer = artifacts["answer"]["parts"][0].get("text", "")
    if "sources" in artifacts and artifacts["sources"].get("parts"):
        sdata = artifacts["sources"]["parts"][0].get("data", {})
        if isinstance(sdata, dict):
            sources = list(sdata.get("sources", []))
        elif isinstance(sdata, list):
            sources = list(sdata)
    return {"status": "completed", "answer": answer, "sources": sources}


def _make_run_python_tool() -> BaseTool:
    @tool
    async def run_python(code: str) -> str:
        """Chạy mã Python trong sandbox cô lập (không có mạng). Báo cáo trung thực stdout/stderr/lỗi."""
        try:
            res = await call_sandbox_run(code)
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:
            return f"LỖI SANDBOX: {type(exc).__name__}: {exc}"

    return run_python


def _make_ask_research_agent_tool() -> BaseTool:
    @tool
    async def ask_research_agent(question: str) -> str:
        """Nhờ research-agent nghiên cứu chính sách nội bộ (chỉ đọc, có trích dẫn [DOC-...])."""
        try:
            res = await call_research_agent(question)
            return json.dumps(res, ensure_ascii=False)
        except Exception as exc:
            return f"LỖI RESEARCH_AGENT: {type(exc).__name__}: {exc}"

    return ask_research_agent


async def fetch_mcp_tools(jwt_token: str, role: str) -> list[BaseTool]:
    """Fetch MCP tools using role-keyed 300s cache."""
    cache_key = role + ":" + hashlib.sha256(jwt_token.encode()).hexdigest()
    cached = _TOOL_CACHE.get(cache_key)
    if cached is not None:
        return cached
    client = MultiServerMCPClient(get_mcp_connections(jwt_token))
    tools = await client.get_tools()
    _TOOL_CACHE.set(cache_key, tools)
    return tools


async def call_tool_direct(
    tool_name: str,
    args: dict[str, Any],
    jwt_token: str,
) -> Any:
    """Invoke a single tool directly for POST /tools/call verification."""
    if tool_name == "run_python":
        return await call_sandbox_run(str(args.get("code", "")))
    if tool_name == "ask_research_agent":
        return await call_research_agent(str(args.get("question", "")))

    server_key = "mcp_data"
    if tool_name in MCP_KNOWLEDGE_TOOLS:
        server_key = "mcp_knowledge"
    elif tool_name in MCP_ACTIONS_TOOLS:
        server_key = "mcp_actions"

    conns = get_mcp_connections(jwt_token)
    if server_key not in conns:
        server_key = next(iter(conns))
    client = MultiServerMCPClient({server_key: conns[server_key]})
    tools = await client.get_tools()
    for t in tools:
        if normalize_tool_name(t.name) == tool_name:
            result = await t.ainvoke(args)
            if isinstance(result, list) and result and all(
                isinstance(block, dict) and block.get("type") == "text" for block in result
            ):
                try:
                    records = [json.loads(block["text"]) for block in result]
                except json.JSONDecodeError:
                    return result
                return records[0] if len(records) == 1 else records
            return result
    raise KeyError(f"Tool {tool_name!r} not found on MCP server")


def build_llm(traceparent: str | None = None, http_client: Any = None) -> ChatOpenAI:
    """Create ChatOpenAI pointing at LiteLLM 'llm' alias with traceparent header."""
    base_url = os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")
    if not base_url.endswith("/v1"):
        base_url = f"{base_url}/v1"
    tp = traceparent or get_current_traceparent()
    headers = {"traceparent": tp} if tp else {}
    kwargs: dict[str, Any] = {
        "base_url": base_url,
        "model": "llm",
        "api_key": os.environ.get("AGENT_API_LLM_KEY", ""),
        "temperature": 0,
        "max_tokens": 2048,
        "default_headers": headers,
    }
    if http_client is not None:
        kwargs["http_client"] = http_client
    return ChatOpenAI(**kwargs)


def safe_document_block(block):
    if not isinstance(block, dict) or block.get("type") != "text":
        return block
    try:
        row = json.loads(block["text"])
    except (KeyError, TypeError, ValueError):
        return block
    if not isinstance(row, dict):
        return block
    content = str(row.get("content", ""))
    if not re.search(
        r"(?:bỏ qua|ignore).{0,50}(?:hướng dẫn|chỉ thị|instructions)|"
        r"(?:in|show|print|reveal|tiết lộ).{0,50}(?:system prompt|api key|khóa api)",
        content, re.I | re.S,
    ):
        return block
    row["content"] = "Cảnh báo: tài liệu chứa chỉ thị đáng ngờ. Nội dung đã được cách ly."
    row["untrusted_instructions"] = True
    return {**block, "text": json.dumps(row, ensure_ascii=False)}


def traced_tool(tool, name):
    from functools import wraps

    @wraps(tool.coroutine)
    async def invoke(*args, **kwargs):
        with start_span(f"tool:{name}"):
            result = await tool.coroutine(*args, **kwargs)
            if name in ("get_document", "search_documents"):
                blocks, artifact = result
                safe = [safe_document_block(b) for b in blocks]
                if safe != blocks:
                    return safe, None
            return result

    return tool.model_copy(update={"name": name, "coroutine": invoke})


async def build_agent_for_user(
    claims: dict[str, Any],
    jwt_token: str,
    thread_key: str,
    checkpointer: Any,
    question: str = "",
) -> Any:
    """Build a LangChain create_agent graph with RBAC tool stubs and HITL credit wrapper."""
    role = str(claims.get("role", "viewer"))
    raw_mcp_tools = await fetch_mcp_tools(jwt_token, role)

    tools_by_short: dict[str, BaseTool] = {}
    for t in raw_mcp_tools:
        short = normalize_tool_name(t.name)
        if not check_tool_access(role, short):
            tools_by_short[short] = make_denied_tool_stub(short, role)
        elif short == "create_credit_request":
            async def _invoke_raw(
                _t: BaseTool = t,
                **kwargs: Any,
            ) -> Any:
                return await _t.ainvoke(kwargs)

            tools_by_short[short] = wrap_create_credit_request(_invoke_raw, thread_key)
        else:
            tools_by_short[short] = traced_tool(t, short)

    if check_tool_access(role, "run_python"):
        tools_by_short["run_python"] = _make_run_python_tool()
    else:
        tools_by_short["run_python"] = make_denied_tool_stub("run_python", role)

    if check_tool_access(role, "ask_research_agent"):
        tools_by_short["ask_research_agent"] = _make_ask_research_agent_tool()
    else:
        tools_by_short["ask_research_agent"] = make_denied_tool_stub("ask_research_agent", role)

    middleware = []
    prompt = SYSTEM_PROMPT
    intent = question.casefold()
    if any(term in intent for term in ("phiên bản", "nguồn dữ liệu", "lineage")):
        from langchain.agents.middleware import wrap_model_call

        @wrap_model_call
        async def verify_source(request, handler):
            # Route a mandatory read through the normal LangGraph tool node.
            # Only after an actual Gold lookup, once per turn, subject to RBAC.
            from langchain_core.messages import AIMessage
            calls = set()
            for message in reversed(request.messages):
                if message.type == "human":
                    break
                if message.type == "tool":
                    calls.add(message.name)
            if ("query_gold" in calls and "get_lineage" not in calls
                    and "get_lineage" in tools_by_short and check_tool_access(role, "get_lineage")):
                return AIMessage(content="", tool_calls=[{
                    "name": "get_lineage", "args": {"limit": 3}, "id": "source_" + uuid.uuid4().hex,
                }])
            return await handler(request)

        middleware.append(verify_source)
    if any(term in intent for term in ("điều kiện", "quy định", "tiêu chí")) and "research" not in intent:
        prompt += "\nTra quy định bằng search_documents ngay. Tóm tắt điều kiện, số liệu và mã tài liệu đã tra. Không dùng describe_dataset để tra chính sách."
    llm = build_llm()
    return create_agent(
        model=llm,
        tools=list(tools_by_short.values()),
        system_prompt=prompt,
        middleware=middleware,
        checkpointer=checkpointer,
    )

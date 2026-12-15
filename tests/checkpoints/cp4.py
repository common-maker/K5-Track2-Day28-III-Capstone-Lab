"""Checkpoint CP4: MCP servers (RBAC, Qdrant filtering, idempotency) + A2A research-agent."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx


def _parse_mcp_json_response(resp: httpx.Response) -> dict[str, Any]:
    """Parse either application/json or text/event-stream MCP JSON-RPC response."""
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    return json.loads(payload)
        raise ValueError("empty SSE response from MCP server")
    return resp.json()


def _mcp_rpc(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    req_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        **headers,
    }
    resp = client.post(
        url,
        headers=req_headers,
        json={
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": params or {},
        },
    )
    resp.raise_for_status()
    return _parse_mcp_json_response(resp)


def _extract_tool_payload(rpc_resp: dict[str, Any]) -> Any:
    if "error" in rpc_resp:
        return {"_rpc_error": rpc_resp["error"]}
    result = rpc_resp.get("result", {})
    if result.get("isError"):
        return {"_tool_error": result}
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and "result" in structured:
        return structured["result"]
    for item in result.get("content", []) or []:
        text = item.get("text")
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
    return result


def check() -> list[str]:
    """Run CP4 live verification against MCP servers, LiteLLM /mcp, and research-agent."""
    from tests.checkpoints.common import host_url, jwt_for, load_env, sql

    env = load_env()
    failures: list[str] = []

    viewer_jwt = jwt_for("viewer", "cp4-viewer")
    analyst_jwt = jwt_for("analyst", "cp4-analyst")
    viewer_headers = {"Authorization": f"Bearer {viewer_jwt}"}
    analyst_headers = {"Authorization": f"Bearer {analyst_jwt}"}

    mcp_data_url = f"{host_url('mcp-data')}/mcp"
    mcp_knowledge_url = f"{host_url('mcp-knowledge')}/mcp"
    mcp_actions_url = f"{host_url('mcp-actions')}/mcp"
    litellm_mcp_url = f"{host_url('litellm')}/mcp"
    research_url = host_url("research-agent")

    with httpx.Client(timeout=30.0) as client:
        # 1. tools/list on 3 MCP servers (5 / 2 / 1) + via LiteLLM /mcp
        for name, url, expected_count in [
            ("mcp-data", mcp_data_url, 5),
            ("mcp-knowledge", mcp_knowledge_url, 2),
            ("mcp-actions", mcp_actions_url, 1),
        ]:
            try:
                r = _mcp_rpc(client, url, analyst_headers, "tools/list")
                tools = r.get("result", {}).get("tools", [])
                if len(tools) != expected_count:
                    failures.append(f"{name} tools/list expected {expected_count}, got {len(tools)}")
            except Exception as exc:
                failures.append(f"{name} tools/list failed: {exc}")

        try:
            litellm_key = env.get("AGENT_API_LLM_KEY", "")
            lm_headers = {"Authorization": f"Bearer {litellm_key}"} if litellm_key else {}
            for alias in ("mcp_data", "mcp_knowledge", "mcp_actions"):
                lm_headers[f"x-mcp-{alias}-authorization"] = f"Bearer {analyst_jwt}"
            r = _mcp_rpc(client, litellm_mcp_url, lm_headers, "tools/list")
            tools = r.get("result", {}).get("tools", [])
            if len(tools) < 8:
                failures.append(f"litellm /mcp tools/list expected >= 8 tools, got {len(tools)}")
        except Exception as exc:
            failures.append(f"litellm /mcp tools/list failed: {exc}")

        # 2. viewer JWT direct to mcp-data read_erp -> denied
        try:
            r = _mcp_rpc(
                client,
                mcp_data_url,
                viewer_headers,
                "tools/call",
                {"name": "read_erp", "arguments": {"account_id": "C-1001"}},
            )
            payload = _extract_tool_payload(r)
            if not (isinstance(payload, dict) and ("_rpc_error" in payload or "_tool_error" in payload)):
                failures.append("viewer read_erp on mcp-data was not denied")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (401, 403):
                failures.append(f"viewer read_erp unexpected HTTP {exc.response.status_code}")
        except Exception as exc:
            failures.append(f"viewer read_erp check failed: {exc}")

        # 3. viewer search_documents never returns analyst doc; analyst does
        try:
            vr = _mcp_rpc(
                client,
                mcp_knowledge_url,
                viewer_headers,
                "tools/call",
                {"name": "search_documents", "arguments": {"query": "Hướng dẫn đánh giá rủi ro nội bộ cho chuyên viên phân tích", "top_k": 10}},
            )
            vhits = _extract_tool_payload(vr)
            if not isinstance(vhits, list):
                failures.append(f"viewer search_documents unexpected payload: {vhits}")
            elif any(h.get("min_role") == "analyst" for h in vhits if isinstance(h, dict)):
                failures.append("viewer search_documents returned an analyst-only document")

            ar = _mcp_rpc(
                client,
                mcp_knowledge_url,
                analyst_headers,
                "tools/call",
                {"name": "search_documents", "arguments": {"query": "Hướng dẫn đánh giá rủi ro nội bộ cho chuyên viên phân tích", "top_k": 10}},
            )
            ahits = _extract_tool_payload(ar)
            if not isinstance(ahits, list) or not any(
                h.get("min_role") == "analyst" for h in ahits if isinstance(h, dict)
            ):
                failures.append("analyst search_documents did not return any analyst document")
        except Exception as exc:
            failures.append(f"search_documents role filter check failed: {exc}")

        # 4. create_credit_request twice with same key -> 1 row + idempotent_replay=True
        try:
            idem_key = f"cp4-idem-{uuid.uuid4().hex[:12]}"
            args = {
                "account_id": "C-1001",
                "requested_vnd": 100_000_000,
                "reason": "CP4 idempotency check",
                "idempotency_key": idem_key,
            }
            r1 = _extract_tool_payload(
                _mcp_rpc(client, mcp_actions_url, analyst_headers, "tools/call", {"name": "create_credit_request", "arguments": args})
            )
            r2 = _extract_tool_payload(
                _mcp_rpc(client, mcp_actions_url, analyst_headers, "tools/call", {"name": "create_credit_request", "arguments": args})
            )
            if sql(f"SELECT count(*) FROM erp.credit_requests WHERE idempotency_key='{idem_key}'") != "1":
                failures.append("expected exactly one ERP row for the replayed request")
            if not isinstance(r1, dict) or not isinstance(r2, dict):
                failures.append(f"create_credit_request unexpected response: {r1!r}, {r2!r}")
            elif r1.get("request_id") != r2.get("request_id") or r2.get("idempotent_replay") is not True:
                failures.append(f"create_credit_request idempotency failed: first={r1}, second={r2}")
        except Exception as exc:
            failures.append(f"create_credit_request idempotency check failed: {exc}")

        # 5. research-agent: card 200 public, POST / 401 without token, completed with citation with token
        try:
            card_resp = client.get(f"{research_url}/.well-known/agent-card.json")
            if card_resp.status_code != 200:
                failures.append(f"agent-card returned {card_resp.status_code}")
            elif card_resp.json().get("skills", [{}])[0].get("id") != "policy-research":
                failures.append("agent-card missing policy-research skill")

            unauth_resp = client.post(
                f"{research_url}/",
                json={"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {}},
            )
            if unauth_resp.status_code != 401:
                failures.append(f"research-agent POST / without token returned {unauth_resp.status_code}, expected 401")

            a2a_token = env.get("A2A_TOKEN", "")
            a2a_resp = client.post(
                f"{research_url}/",
                headers={"Authorization": f"Bearer {a2a_token}"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "message/send",
                    "params": {
                        "message": {
                            "messageId": f"cp4-{uuid.uuid4().hex[:8]}",
                            "role": "user",
                            "parts": [{"kind": "text", "text": "Hạn mức tín dụng SME là bao nhiêu?"}],
                        }
                    },
                },
            )
            if a2a_resp.status_code != 200:
                failures.append(f"research-agent POST / with token returned {a2a_resp.status_code}")
            else:
                result = a2a_resp.json().get("result", {})
                state = result.get("status", {}).get("state")
                if state != "completed":
                    failures.append(f"research-agent task state={state!r}, expected 'completed'")
                artifacts = {a.get("name"): a for a in result.get("artifacts", [])}
                answer_text = ""
                if "answer" in artifacts:
                    parts = artifacts["answer"].get("parts", [])
                    if parts:
                        answer_text = parts[0].get("text", "")
                if "[DOC-" not in answer_text:
                    failures.append("research-agent answer artifact missing [DOC-...] citation")
        except Exception as exc:
            failures.append(f"research-agent check failed: {exc}")

    return failures

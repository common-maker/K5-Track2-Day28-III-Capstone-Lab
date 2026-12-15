import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import sys
import time
import types
from unittest.mock import AsyncMock

import prometheus_client
from fastapi.testclient import TestClient


def _find_spec_safe(name: str):
    try:
        return importlib.util.find_spec(name)
    except (ModuleNotFoundError, ValueError):
        return None


def _install_common_stubs_if_missing() -> list[str]:
    created: list[str] = []
    if _find_spec_safe("services.common") is None and "services.common" not in sys.modules:
        common_pkg = types.ModuleType("services.common")
        common_pkg.__path__ = []
        sys.modules["services.common"] = common_pkg
        created.append("services.common")

    if _find_spec_safe("services.common.auth") is None:
        auth_mod = sys.modules.get("services.common.auth")
        if auth_mod is None:
            auth_mod = types.ModuleType("services.common.auth")
            sys.modules["services.common.auth"] = auth_mod
            created.append("services.common.auth")

        KNOWN_ROLES = {"viewer", "analyst", "admin", "research"}

        def _b64url_encode(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

        def _b64url_decode(s: str) -> bytes:
            pad = "=" * (-len(s) % 4)
            return base64.urlsafe_b64decode(s + pad)

        def verify_bearer_token(auth_header: str | None, expected_token: str) -> None:
            if not auth_header or not expected_token:
                raise PermissionError("missing or invalid bearer token")
            if not hmac.compare_digest(auth_header, f"Bearer {expected_token}"):
                raise PermissionError("invalid bearer token")

        def issue_jwt(sub: str, role: str, secret: str, ttl_seconds: int = 3600) -> str:
            if role not in KNOWN_ROLES:
                raise ValueError(f"unknown role: {role}")
            now = int(time.time())
            header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
            payload = _b64url_encode(
                json.dumps(
                    {
                        "iss": "vin-day28",
                        "sub": sub,
                        "role": role,
                        "iat": now,
                        "exp": now + ttl_seconds,
                    }
                ).encode()
            )
            signing_input = f"{header}.{payload}".encode("ascii")
            sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
            return f"{header}.{payload}.{sig}"

        def verify_jwt(token: str, secret: str) -> dict:
            parts = token.split(".")
            if len(parts) != 3:
                raise ValueError("malformed jwt")
            h_b64, p_b64, s_b64 = parts
            header = json.loads(_b64url_decode(h_b64))
            if header.get("alg") != "HS256":
                raise ValueError("invalid alg")
            signing_input = f"{h_b64}.{p_b64}".encode("ascii")
            expected_sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
            if not hmac.compare_digest(s_b64, expected_sig):
                raise ValueError("invalid signature")
            claims = json.loads(_b64url_decode(p_b64))
            if claims.get("iss") != "vin-day28":
                raise ValueError("invalid issuer")
            if int(claims["exp"]) <= int(time.time()):
                raise ValueError("expired")
            return claims

        if not hasattr(auth_mod, "verify_bearer_token"):
            auth_mod.verify_bearer_token = verify_bearer_token
        if not hasattr(auth_mod, "issue_jwt"):
            auth_mod.issue_jwt = issue_jwt
        if not hasattr(auth_mod, "verify_jwt"):
            auth_mod.verify_jwt = verify_jwt

    if _find_spec_safe("services.common.metrics") is None:
        metrics_mod = sys.modules.get("services.common.metrics")
        if metrics_mod is None:
            metrics_mod = types.ModuleType("services.common.metrics")
            sys.modules["services.common.metrics"] = metrics_mod
            created.append("services.common.metrics")
        if not hasattr(metrics_mod, "day28_a2a_tasks_total"):
            metrics_mod.day28_a2a_tasks_total = prometheus_client.Counter(
                "day28_a2a_tasks_total",
                "Total A2A tasks",
                ["outcome"],
            )

    return created


_CREATED_STUBS = _install_common_stubs_if_missing()

from services.common.auth import verify_jwt  # noqa: E402
from services.common.metrics import day28_a2a_tasks_total  # noqa: E402
import services.research_agent.app as ra_app  # noqa: E402
from services.research_agent.app import app, extract_citations  # noqa: E402

for _stub_name in _CREATED_STUBS:
    sys.modules.pop(_stub_name, None)

TEST_A2A_TOKEN = "a2a-unit-test-token-32-chars-min!"
TEST_JWT_SECRET = "jwt-unit-test-secret-32-chars-min"


def _send_payload(text: str = "Hạn mức tín dụng SME là bao nhiêu?") -> dict:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "message/send",
        "params": {
            "message": {
                "messageId": "msg-1",
                "role": "user",
                "parts": [{"kind": "text", "text": text}],
            }
        },
    }


def test_agent_card_public_and_post_requires_token(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", "t" * 32)
    c = TestClient(app)
    card = c.get("/.well-known/agent-card.json")
    assert card.status_code == 200
    card_json = card.json()
    assert card_json["skills"][0]["id"] == "policy-research"
    assert card_json["name"]
    assert card_json["description"]
    assert card_json["url"]
    assert "capabilities" in card_json
    assert c.post("/", json={"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {}}).status_code == 401
    assert (
        c.post(
            "/",
            headers={"Authorization": "Bearer wrong-token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {}},
        ).status_code
        == 401
    )


def test_health_and_metrics_public():
    c = TestClient(app)
    assert c.get("/health").status_code == 200
    assert c.get("/metrics").status_code == 200


def test_extract_citations():
    assert extract_citations("Trần sme 400 triệu [DOC-CREDIT-02], xem [DOC-CREDIT-05].") == [
        "DOC-CREDIT-02",
        "DOC-CREDIT-05",
    ]
    assert extract_citations("Lặp [DOC-A-01] và [DOC-B-02] rồi [DOC-A-01].") == [
        "DOC-A-01",
        "DOC-B-02",
    ]


def test_message_send_completed_with_artifacts_and_jwt(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", TEST_A2A_TOKEN)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("RESEARCH_AGENT_LLM_KEY", "sk-test-key")

    seen_tokens: list[str] = []

    async def fake_search(query: str, jwt_token: str, top_k: int = 4) -> list[dict]:
        seen_tokens.append(jwt_token)
        assert top_k == 4
        return [
            {"id": "DOC-CREDIT-02", "title": "Hạn mức SME", "content": "Trần 400 triệu VND."},
            {"id": "DOC-CREDIT-05", "title": "Phê duyệt", "content": "Cần analyst đề xuất."},
        ]

    async def fake_llm(question: str, hits: list[dict]) -> str:
        assert len(hits) == 2
        return "Trần tín dụng SME là 400 triệu VND [DOC-CREDIT-02]. Cần đề xuất hợp lệ [DOC-CREDIT-05]."

    monkeypatch.setattr(ra_app, "search_knowledge", fake_search)
    monkeypatch.setattr(ra_app, "synthesize_answer", fake_llm)

    before = day28_a2a_tasks_total.labels(outcome="completed")._value.get()
    c = TestClient(app)
    resp = c.post(
        "/",
        headers={"Authorization": f"Bearer {TEST_A2A_TOKEN}"},
        json=_send_payload(),
    )
    assert resp.status_code == 200
    body = resp.json()
    result = body["result"]
    assert result["status"]["state"] == "completed"

    artifacts = {a["name"]: a for a in result["artifacts"]}
    assert "answer" in artifacts
    assert "sources" in artifacts
    answer_text = artifacts["answer"]["parts"][0]["text"]
    assert "[DOC-CREDIT-02]" in answer_text

    sources_part = artifacts["sources"]["parts"][0]
    sources_data = sources_part["data"]
    doc_ids = sources_data["sources"] if isinstance(sources_data, dict) else sources_data
    assert doc_ids == ["DOC-CREDIT-02", "DOC-CREDIT-05"]

    assert len(seen_tokens) == 1
    claims = verify_jwt(seen_tokens[0], TEST_JWT_SECRET)
    assert claims["role"] == "research"
    assert claims["sub"] == "research-agent"
    assert claims["exp"] - claims["iat"] == 120

    after = day28_a2a_tasks_total.labels(outcome="completed")._value.get()
    assert after == before + 1


def test_message_send_search_exception_returns_failed(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", TEST_A2A_TOKEN)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)

    monkeypatch.setattr(
        ra_app,
        "search_knowledge",
        AsyncMock(side_effect=RuntimeError("mcp-knowledge unreachable")),
    )

    before = day28_a2a_tasks_total.labels(outcome="failed")._value.get()
    c = TestClient(app)
    resp = c.post(
        "/",
        headers={"Authorization": f"Bearer {TEST_A2A_TOKEN}"},
        json=_send_payload(),
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["status"]["state"] == "failed"
    msg_text = result["status"]["message"]["parts"][0]["text"]
    assert msg_text
    assert day28_a2a_tasks_total.labels(outcome="failed")._value.get() == before + 1


def test_message_send_llm_exception_returns_failed(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", TEST_A2A_TOKEN)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)

    monkeypatch.setattr(
        ra_app,
        "search_knowledge",
        AsyncMock(return_value=[{"id": "DOC-CREDIT-01", "content": "Nội dung."}]),
    )
    monkeypatch.setattr(
        ra_app,
        "synthesize_answer",
        AsyncMock(side_effect=RuntimeError("litellm 503")),
    )

    before = day28_a2a_tasks_total.labels(outcome="failed")._value.get()
    c = TestClient(app)
    resp = c.post(
        "/",
        headers={"Authorization": f"Bearer {TEST_A2A_TOKEN}"},
        json=_send_payload(),
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["status"]["state"] == "failed"
    assert result["status"]["message"]["parts"][0]["text"]
    assert day28_a2a_tasks_total.labels(outcome="failed")._value.get() == before + 1


def test_message_send_timeout_returns_failed(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", TEST_A2A_TOKEN)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setattr(ra_app, "TASK_TIMEOUT_SECONDS", 0.05)

    async def slow_search(query: str, jwt_token: str, top_k: int = 4) -> list[dict]:
        await asyncio.sleep(0.5)
        return []

    monkeypatch.setattr(ra_app, "search_knowledge", slow_search)

    before = day28_a2a_tasks_total.labels(outcome="failed")._value.get()
    c = TestClient(app)
    resp = c.post(
        "/",
        headers={"Authorization": f"Bearer {TEST_A2A_TOKEN}"},
        json=_send_payload(),
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["status"]["state"] == "failed"
    assert "timeout" in result["status"]["message"]["parts"][0]["text"].lower()
    assert day28_a2a_tasks_total.labels(outcome="failed")._value.get() == before + 1

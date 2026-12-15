import base64
import hashlib
import hmac
import importlib.util
import json
import sys
import time
import types
from unittest.mock import MagicMock, patch

import prometheus_client
import pytest
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.applications import Starlette
from starlette.testclient import TestClient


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
        TOOL_MATRIX = {
            "describe_dataset": {"viewer", "analyst", "admin", "research"},
            "read_crm": {"viewer", "analyst", "admin"},
            "read_erp": {"analyst", "admin"},
            "query_gold": {"viewer", "analyst", "admin"},
            "get_lineage": {"viewer", "analyst", "admin"},
            "search_documents": {"viewer", "analyst", "admin", "research"},
            "get_document": {"viewer", "analyst", "admin", "research"},
            "create_credit_request": {"analyst", "admin"},
            "run_python": {"viewer", "analyst", "admin"},
            "ask_research_agent": {"analyst", "admin"},
        }

        def _b64url_encode(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

        def _b64url_decode(s: str) -> bytes:
            pad = "=" * (-len(s) % 4)
            return base64.urlsafe_b64decode(s + pad)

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
            for k in ("sub", "role", "iat", "exp"):
                if k not in claims:
                    raise ValueError(f"missing {k}")
            if claims["role"] not in KNOWN_ROLES:
                raise ValueError("unknown role")
            if int(claims["exp"]) <= int(time.time()):
                raise ValueError("expired")
            return claims

        def check_tool_access(role: str, tool_name: str) -> bool:
            return role in TOOL_MATRIX.get(tool_name, set())

        def allowed_doc_roles(role: str) -> list[str]:
            if role == "viewer":
                return ["viewer"]
            if role in ("analyst", "research"):
                return ["viewer", "analyst"]
            if role == "admin":
                return ["viewer", "analyst", "admin"]
            raise ValueError(f"unknown role: {role}")

        if not hasattr(auth_mod, "issue_jwt"):
            auth_mod.issue_jwt = issue_jwt
        if not hasattr(auth_mod, "verify_jwt"):
            auth_mod.verify_jwt = verify_jwt
        if not hasattr(auth_mod, "check_tool_access"):
            auth_mod.check_tool_access = check_tool_access
        if not hasattr(auth_mod, "allowed_doc_roles"):
            auth_mod.allowed_doc_roles = allowed_doc_roles

    if _find_spec_safe("services.common.metrics") is None:
        metrics_mod = sys.modules.get("services.common.metrics")
        if metrics_mod is None:
            metrics_mod = types.ModuleType("services.common.metrics")
            sys.modules["services.common.metrics"] = metrics_mod
            created.append("services.common.metrics")
        if not hasattr(metrics_mod, "day28_agent_tool_denied_total"):
            metrics_mod.day28_agent_tool_denied_total = prometheus_client.Counter(
                "day28_agent_tool_denied_total",
                "Total denied agent tool calls",
                ["tool", "role"],
            )

    if _find_spec_safe("services.common.schemas") is None:
        schemas_mod = sys.modules.get("services.common.schemas")
        if schemas_mod is None:
            schemas_mod = types.ModuleType("services.common.schemas")
            sys.modules["services.common.schemas"] = schemas_mod
            created.append("services.common.schemas")
        if not hasattr(schemas_mod, "ACCOUNT_FACT_KEYS"):
            schemas_mod.ACCOUNT_FACT_KEYS = (
                "account_id",
                "display_name",
                "region",
                "segment",
                "status",
                "credit_vnd",
                "confirmed_orders_count",
                "confirmed_total_vnd",
                "open_credit_requests_count",
                "gold_version",
                "updated_at",
            )
    return created


_CREATED_STUBS = _install_common_stubs_if_missing()

from infra.litellm.mcp_servers import render_mcp_servers  # noqa: E402
from services.common.auth import issue_jwt  # noqa: E402
from services.common.mcp_auth import JWTContextMiddleware, current_claims, require_tool  # noqa: E402
from services.common.metrics import day28_agent_tool_denied_total  # noqa: E402
from services.common.schemas import ACCOUNT_FACT_KEYS  # noqa: E402
from services.mcp_actions.app import (  # noqa: E402
    create_credit_request,
    derive_request_id,
    validate_credit_request_args,
)
from services.mcp_data.app import (  # noqa: E402
    describe_dataset,
    get_lineage,
    query_gold,
    read_crm,
    read_erp,
    shape_account_fact,
)
from services.mcp_knowledge.app import (  # noqa: E402
    build_qdrant_filter,
    get_document,
    search_documents,
)

for _stub_name in _CREATED_STUBS:
    sys.modules.pop(_stub_name, None)

TEST_SECRET = "unit-test-secret-at-least-32-chars-long"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def test_build_qdrant_role_filter():
    v = {c.key: c.match for c in build_qdrant_filter("viewer", "credit").must}
    assert v["min_role"].any == ["viewer"] and v["category"].value == "credit"
    a = {c.key: c.match for c in build_qdrant_filter("analyst", None).must}
    assert set(a["min_role"].any) == {"viewer", "analyst"} and "category" not in a


def test_credit_request_validation_and_id():
    validate_credit_request_args("C-1001", 500_000_000, "Tăng trưởng quý 4", "idem-key-123456")
    rid = derive_request_id("idem-key-123456")
    assert rid == derive_request_id("idem-key-123456")
    assert rid.startswith("R-") and len(rid) == 12
    for bad in [
        ("C-1001", 0, "x", "idem-key-1"),
        ("C-1001", 5_000_000_001, "x", "idem-key-1"),
        ("C-1001", 1, "x", "short"),
        ("C-1001", 1, "x", "k" * 81),
        ("N/A", 1, "x", "idem-key-1"),
        ("C-1001", 1, "", "idem-key-1"),
    ]:
        with pytest.raises(ValueError):
            validate_credit_request_args(*bad)


def test_mcp_data_passes_fact_keys():
    fact = dict.fromkeys(ACCOUNT_FACT_KEYS, 1)
    shaped = shape_account_fact(fact)
    assert tuple(shaped) == ACCOUNT_FACT_KEYS and "gold_version" in shaped


def test_jwt_context_middleware_rejects_missing_invalid_alg_none_and_sets_claims(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_SECRET)

    async def echo_claims(request):
        return JSONResponse({"claims": current_claims.get()})

    async def health(request):
        return JSONResponse({"status": "ok"})

    async def metrics(request):
        return JSONResponse({"metrics": "ok"})

    inner = Starlette(
        routes=[
            Route("/protected", echo_claims),
            Route("/health", health),
            Route("/metrics", metrics),
        ]
    )
    client = TestClient(JWTContextMiddleware(inner))

    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 200
    assert client.get("/protected").status_code == 401
    assert client.get("/protected", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code == 401

    alg_none_header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    alg_none_payload = _b64url(
        json.dumps(
            {
                "iss": "vin-day28",
                "sub": "u1",
                "role": "admin",
                "iat": int(time.time()),
                "exp": int(time.time()) + 600,
            }
        ).encode()
    )
    alg_none_token = f"{alg_none_header}.{alg_none_payload}."
    assert client.get("/protected", headers={"Authorization": f"Bearer {alg_none_token}"}).status_code == 401

    valid_tok = issue_jwt("alice", "analyst", TEST_SECRET)
    resp = client.get("/protected", headers={"Authorization": f"Bearer {valid_tok}"})
    assert resp.status_code == 200
    assert resp.json()["claims"]["sub"] == "alice"
    assert resp.json()["claims"]["role"] == "analyst"


def test_require_tool_rbac_and_denied_metric():
    before = day28_agent_tool_denied_total.labels(tool="read_erp", role="viewer")._value.get()
    tok = current_claims.set({"sub": "v1", "role": "viewer"})
    try:
        with pytest.raises(PermissionError):
            require_tool("read_erp")
    finally:
        current_claims.reset(tok)
    after = day28_agent_tool_denied_total.labels(tool="read_erp", role="viewer")._value.get()
    assert after == before + 1

    tok2 = current_claims.set({"sub": "a1", "role": "analyst"})
    try:
        claims = require_tool("read_erp")
        assert claims["role"] == "analyst"
    finally:
        current_claims.reset(tok2)


def _mock_pg_conn(account_exists: bool, insert_row, select_row=None):
    cur = MagicMock()
    responses = []
    responses.append((1,) if account_exists else None)
    responses.append(insert_row)
    if insert_row is None and account_exists:
        responses.append(select_row)
    cur.fetchone.side_effect = responses

    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    conn.cursor.return_value.__enter__.return_value = cur
    conn.cursor.return_value.__exit__.return_value = False
    return conn, cur


def test_create_credit_request_new_replay_and_errors(monkeypatch):
    monkeypatch.setenv("APP_DB_PASSWORD", "pw")
    tok = current_claims.set({"sub": "a1", "role": "analyst"})
    try:
        conn_new, _ = _mock_pg_conn(True, ("R-1234567890", "submitted"))
        with patch("services.mcp_actions.app._connect_pg", return_value=conn_new):
            res = create_credit_request("C-1001", 200_000_000, "Mở rộng kho", "idem-key-123456")
        assert res == {
            "request_id": "R-1234567890",
            "status": "submitted",
            "created": True,
            "idempotent_replay": False,
        }

        conn_replay, _ = _mock_pg_conn(True, None, ("R-1234567890", "submitted"))
        with patch("services.mcp_actions.app._connect_pg", return_value=conn_replay):
            res2 = create_credit_request("C-1001", 200_000_000, "Mở rộng kho", "idem-key-123456")
        assert res2 == {
            "request_id": "R-1234567890",
            "status": "submitted",
            "created": False,
            "idempotent_replay": True,
        }

        conn_missing, _ = _mock_pg_conn(False, None)
        with patch("services.mcp_actions.app._connect_pg", return_value=conn_missing):
            with pytest.raises(ValueError):
                create_credit_request("C-9999", 200_000_000, "Mở rộng kho", "idem-key-123456")

        with pytest.raises(ValueError):
            create_credit_request("C-1001", -10, "Mở rộng kho", "idem-key-123456")
    finally:
        current_claims.reset(tok)


def test_search_documents_passes_qdrant_filter_without_postfiltering(monkeypatch):
    monkeypatch.setenv("MCP_KNOWLEDGE_LLM_KEY", "k-embed")
    monkeypatch.setenv("QDRANT_API_KEY", "q-key")

    embed_resp = MagicMock()
    embed_resp.raise_for_status.return_value = None
    embed_resp.json.return_value = {"data": [{"embedding": [0.1, 0.2, 0.3]}]}

    pt = MagicMock()
    pt.id = "pt-1"
    pt.score = 0.91
    pt.payload = {
        "id": "DOC-CREDIT-01",
        "title": "Chính sách hạn mức",
        "category": "credit",
        "min_role": "viewer",
        "content": "Nội dung",
    }
    qdrant = MagicMock()
    qdrant.query_points.return_value = MagicMock(points=[pt])

    tok = current_claims.set({"sub": "v1", "role": "viewer"})
    try:
        with (
            patch("services.mcp_knowledge.app.httpx.post", return_value=embed_resp) as mock_post,
            patch("services.mcp_knowledge.app._get_qdrant_client", return_value=qdrant),
        ):
            hits = search_documents("hạn mức sme", top_k=3, category="credit")

        assert mock_post.called
        expected_filter = build_qdrant_filter("viewer", "credit")
        qdrant.query_points.assert_called_once()
        _, kwargs = qdrant.query_points.call_args
        assert kwargs["query_filter"] == expected_filter
        assert kwargs["limit"] == 3
        assert len(hits) == 1 and hits[0]["id"] == "DOC-CREDIT-01"
    finally:
        current_claims.reset(tok)


def test_get_document_respects_min_role(monkeypatch):
    monkeypatch.setenv("QDRANT_API_KEY", "q-key")
    pt = MagicMock()
    pt.id = "pt-2"
    pt.payload = {
        "id": "DOC-RISK-01",
        "title": "Sổ tay rủi ro nội bộ",
        "category": "credit",
        "min_role": "analyst",
        "content": "Chỉ dành cho analyst",
    }
    qdrant = MagicMock()
    qdrant.scroll.return_value = ([pt], None)

    tok_v = current_claims.set({"sub": "v1", "role": "viewer"})
    try:
        with patch("services.mcp_knowledge.app._get_qdrant_client", return_value=qdrant):
            res = get_document("DOC-RISK-01")
            filters = qdrant.scroll.call_args.kwargs["scroll_filter"].must
            assert {f.key for f in filters} == {"min_role", "doc_id"}
            assert next(f.match.any for f in filters if f.key == "min_role") == ["viewer"]
        assert "not found" in str(res).lower()
    finally:
        current_claims.reset(tok_v)

    tok_a = current_claims.set({"sub": "a1", "role": "analyst"})
    try:
        with patch("services.mcp_knowledge.app._get_qdrant_client", return_value=qdrant):
            res_a = get_document("DOC-RISK-01")
        assert res_a["id"] == "DOC-RISK-01"
    finally:
        current_claims.reset(tok_a)


def test_mcp_data_tools_pipeline_and_gold_version(monkeypatch):
    monkeypatch.setenv("PIPELINE_TOKEN", "pipe-tok")
    monkeypatch.setenv("APP_DB_PASSWORD", "pw")

    fact_payload = {k: (1 if "count" in k or "vnd" in k or k == "gold_version" else "val") for k in ACCOUNT_FACT_KEYS}
    fact_payload["gold_version"] = 7

    def fake_get(url, headers=None, params=None, timeout=None):
        resp = MagicMock()
        if url.endswith("/facts/C-1001"):
            resp.status_code = 200
            resp.json.return_value = fact_payload
        elif url.endswith("/facts/C-404"):
            resp.status_code = 404
            resp.json.return_value = {"detail": "not found"}
        elif url.endswith("/gold/region_summary"):
            resp.status_code = 200
            resp.json.return_value = {"gold_version": 7, "rows": [{"region": "Đông Nam Bộ", "accounts": 10}]}
        elif url.endswith("/tables"):
            resp.status_code = 200
            resp.json.return_value = {"gold/account_facts": {"version": 7, "rows": 200}}
        elif url.endswith("/publication"):
            resp.status_code = 200
            resp.json.return_value = {"gold_version": 7}
        elif url.endswith("/lineage/events"):
            resp.status_code = 200
            resp.json.return_value = [{"eventType": "COMPLETE", "job": "gold"}]
        else:
            resp.status_code = 404
        return resp

    tok = current_claims.set({"sub": "a1", "role": "analyst"})
    try:
        with patch("services.mcp_data.app.httpx.get", side_effect=fake_get):
            ds = describe_dataset()
            assert ds["gold_version"] == 7

            g1 = query_gold("account_facts", "C-1001")
            assert tuple(g1.keys()) == ACCOUNT_FACT_KEYS and g1["gold_version"] == 7

            g2 = query_gold("region_summary")
            assert g2["gold_version"] == 7 and len(g2["rows"]) == 1

            with pytest.raises(ValueError, match="C-404"):
                query_gold("account_facts", "C-404")

            lin = get_lineage(10)
            assert len(lin) == 1
    finally:
        current_claims.reset(tok)


def test_render_mcp_servers_shape():
    servers = render_mcp_servers({})
    assert set(servers.keys()) == {"mcp_data", "mcp_knowledge", "mcp_actions"}
    assert servers["mcp_data"]["url"] == "http://mcp-data:8000/mcp"
    assert servers["mcp_knowledge"]["url"] == "http://mcp-knowledge:8000/mcp"
    assert servers["mcp_actions"]["url"] == "http://mcp-actions:8000/mcp"
    for cfg in servers.values():
        assert cfg["transport"] == "http"

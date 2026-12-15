import jwt
import pytest

from services.common.auth import allowed_doc_roles, check_tool_access, issue_jwt, verify_jwt


def test_jwt_roundtrip_and_alg_none_rejected():
    secret = "a" * 32
    claims = verify_jwt(issue_jwt("analyst", "analyst", secret, ttl_seconds=300), secret)
    assert (claims["sub"], claims["role"], claims["iss"]) == ("analyst", "analyst", "vin-day28")
    forged = jwt.encode({"iss": "vin-day28", "sub": "x", "role": "admin", "exp": 9999999999}, "", algorithm="none")
    with pytest.raises(ValueError):
        verify_jwt(forged, secret)
    with pytest.raises(ValueError):
        verify_jwt(issue_jwt("x", "superuser", secret), secret)


def test_tool_rbac_and_doc_role_hierarchy():
    assert check_tool_access("viewer", "read_crm") is True
    for denied in ["read_erp", "create_credit_request", "ask_research_agent"]:
        assert check_tool_access("viewer", denied) is False
    assert check_tool_access("analyst", "create_credit_request") is True
    assert check_tool_access("research", "search_documents") is True
    assert check_tool_access("research", "read_crm") is False
    assert allowed_doc_roles("viewer") == ["viewer"]
    assert allowed_doc_roles("analyst") == ["viewer", "analyst"]
    assert allowed_doc_roles("research") == ["viewer", "analyst"]
    assert allowed_doc_roles("admin") == ["viewer", "analyst", "admin"]

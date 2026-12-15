import hmac
import time

DOC_ROLES = {"viewer": ["viewer"], "analyst": ["viewer", "analyst"],
             "research": ["viewer", "analyst"], "admin": ["viewer", "analyst", "admin"]}
PUBLIC = {"describe_dataset", "search_documents", "get_document"}
READ = PUBLIC | {"read_crm", "query_gold", "get_lineage", "run_python"}
FULL = READ | {"read_erp", "create_credit_request", "ask_research_agent"}
TOOL_ROLES = {"research": PUBLIC, "viewer": READ, "analyst": FULL, "admin": FULL}


def issue_jwt(sub, role, secret, ttl_seconds=3600):
    import jwt

    if role not in TOOL_ROLES or not sub or not secret:
        raise ValueError("Invalid identity or key")
    now = int(time.time())
    return jwt.encode(dict(sub=sub, role=role, iss="vin-day28", iat=now,
                           exp=now + ttl_seconds), secret, algorithm="HS256")


def verify_jwt(token, secret):
    import jwt

    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"], issuer="vin-day28",
                            options={"require": ["exp", "sub", "role", "iat"]})
        if not secret or not claims["sub"] or claims["role"] not in TOOL_ROLES:
            raise ValueError("Invalid claims")
        return claims
    except (jwt.PyJWTError, TypeError) as exc:
        raise ValueError("Invalid JWT") from exc


def check_tool_access(role, tool_name):
    return tool_name in TOOL_ROLES.get(role, ())


def allowed_doc_roles(role):
    return list(DOC_ROLES.get(role, ()))


def verify_bearer_token(auth_header, expected_token):
    if not expected_token or not hmac.compare_digest(
        (auth_header or "").encode(), f"Bearer {expected_token}".encode()
    ):
        raise PermissionError("Invalid bearer token")

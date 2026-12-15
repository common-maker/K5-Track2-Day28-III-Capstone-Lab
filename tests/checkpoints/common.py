from dotenv import dotenv_values
from scripts.cli import ROOT, compose
from services.common.auth import issue_jwt

PORTS = {"agent-api": 28101, "airflow": 28102, "minio": 28103, "grafana": 28105,
         "prometheus": 28106, "qdrant": 28107, "litellm": 28108, "langfuse-web": 28109,
         "research-agent": 28111, "mcp-data": 28112, "mcp-knowledge": 28113,
         "mcp-actions": 28114, "connect": 28115, "pipeline": 28116}


def load_env():
    return dict(dotenv_values(ROOT / ".env"))


def host_url(service):
    return f"http://127.0.0.1:{PORTS[service]}"


def jwt_for(role, sub=None):
    return issue_jwt(sub or role, role, load_env()["JWT_SECRET"])


def compose_exec(service, *cmd):
    return compose("exec", "-T", service, *cmd, capture=True).strip()


def sql(query):
    return compose_exec("postgres", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                        "-U", "postgres", "-d", "capstone", "-c", query)

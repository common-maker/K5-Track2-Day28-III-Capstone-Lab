import subprocess
import sys
from fnmatch import fnmatchcase

OWNERSHIP = {
    "lane-a": """.gitattributes .gitignore .dockerignore .env.example pyproject.toml Makefile scripts/* services/__init__.py
        services/common/* compose.yaml compose.gpu.yaml compose/data.yaml infra/__init__.py infra/postgres/* infra/minio/* infra/litellm/*
        infra/debezium/* services/embed_server/* services/pipeline/* contracts/* airflow/* tests/__init__.py
        tests/verify_checkpoints.py tests/checkpoints/__init__.py tests/checkpoints/common.py tests/checkpoints/cp[123].py
        tests/unit/__init__.py tests/unit/compose_util.py evidence/cp[123]* evidence/memory* docs/GOLD.md""".split(),
    "lane-b": """services/mcp_data/* services/mcp_knowledge/* services/mcp_actions/* services/research_agent/*
        services/sandbox_image/* services/sandbox_runner/* services/agent_api/* services/common/mcp_auth.py
        infra/litellm/mcp_servers.py compose/agents.yaml tests/checkpoints/cp[45].py evidence/cp[45]*""".split(),
    "lane-c": """data_gen/* infra/prometheus/* infra/grafana/* compose/obs.yaml tests/checkpoints/cp6.py
        tests/acceptance_runner.py README.md TEAM.md submission/* evidence/cp[67]*""".split()
}
for lane, names in zip(OWNERSHIP, [
    "auth cli stack_lock ownership compose_files litellm_render pipeline_logic docs_and_dags",
    "mcp_and_filters research_agent sandbox_runner agent_hitl",
    "datagen observability_configs acceptance_assertions",
]):
    OWNERSHIP[lane].extend(f"tests/unit/test_{name}.py" for name in names.split())


def owner_of(path):
    matches = [(len(p), lane) for lane, patterns in OWNERSHIP.items()
               for p in patterns if fnmatchcase(path, p)]
    return max(matches, default=(0, None))[1]


def violations(lane, changed):
    return [p for p in changed if not p.startswith("docs/superpowers/") and owner_of(p) != lane]


if __name__ == "__main__":
    lane = sys.argv[1]
    if lane not in OWNERSHIP:
        sys.exit("Unknown lane")
    paths = subprocess.check_output(["git", "diff", "--name-only", "main...HEAD"], text=True)
    errors = violations(lane, paths.splitlines())
    if errors:
        sys.exit("\n".join(errors))

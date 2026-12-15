# Day 28 Internal Data Assistant (Portfolio Dual-LLM Edition) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the complete 22-service Day 28 Internal Data Assistant (`vin-day28`) as a reproducible, Windows-compatible portfolio project with a single `LLM_MODE=cloud|local` switch and full 10-case acceptance verification.

**Architecture:** Four segmented Docker Compose planes (Data/Lakehouse, Agent/MCP/A2A/Sandbox, Observability, Infra) run locally on `127.0.0.1:28101–28116` using a lightweight offline 384-dim ONNX embedding server (`embed-server`; `vllm-embedding` kept behind an optional `vllm` profile). LiteLLM exposes uniform `llm` and `embed` aliases plus `/mcp`, so one CLI switch (`cloud` via `.llm.env` vs `local` via a containerized `ollama` Qwen profile) changes the model without touching downstream services.

**Tech Stack:** Docker Compose, Python 3.13 (host) / 3.12 (services) / 3.11 (Airflow image), FastAPI, PostgreSQL 16 + pgvector, Debezium 3.2 + Kafka 3.9 KRaft, Airflow 2.11 (LocalExecutor), DuckDB + `deltalake` + `pyarrow` + MinIO, Qdrant 1.20, `fastembed` (`paraphrase-multilingual-MiniLM-L12-v2`, 384-dim), LiteLLM 1.111, Ollama (`qwen2.5:3b`), Python `mcp` SDK (streamable HTTP), `a2a-sdk`, LangChain `create_agent` + LangGraph `PostgresSaver`/`interrupt`, Docker SDK, Prometheus 3.5, Grafana 12.1, Langfuse 3.227 + ClickHouse + Redis, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-15-day28-portfolio-design.md` (with `docs/ARCHITECTURE.md`, `docs/SERVICES.md`, `docs/DATA-SPEC.md`, `docs/API-SPEC.md`, `pseudocode/*.md`, `tests/ACCEPTANCE.md`).

## Global Constraints

- Compose project name `vin-day28`; every long-running container has `mem_limit` and a healthcheck (external readiness check where the image lacks curl, e.g. Qdrant).
- Host ports bind `127.0.0.1` only: `agent-api` 28101, `airflow` 28102, `minio` 28103/28104, `grafana` 28105, `prometheus` 28106, `qdrant` 28107, `litellm` 28108, `langfuse-web` 28109, `research-agent` 28111, `mcp-data` 28112, `mcp-knowledge` 28113, `mcp-actions` 28114, `connect` 28115, `pipeline` 28116.
- **Docker memory:** Docker Desktop's WSL2 VM defaults to 50% of host RAM (~7.8 GiB here). `%USERPROFILE%\.wslconfig` MUST set `[wsl2] memory=12GB` and `swap=8GB`; `cli.py up` refuses to start if `docker info` reports `MemTotal < 11 GiB`.
- **Build context:** every custom service image builds with `context: .` (repo root) and `dockerfile: services/<pkg>/Dockerfile`; each Dockerfile copies `services/__init__.py`, `services/common/`, and its own `services/<pkg>/` so `import services.common.auth` works identically on host and in containers.
- Python packages use underscores (`services/agent_api`, `data_gen`); Compose service names use hyphens (`agent-api`).
- All text/shell/SQL/YAML/Dockerfiles are LF (`.gitattributes` `* text=auto eol=lf`); this host has `core.autocrlf=true`, so `.gitattributes` lands before any script.
- JWT: fixed `HS256` (`alg=none` rejected), `iss="vin-day28"`, required `sub`, `role`, `iat`, `exp`; roles `{"viewer","analyst","admin","research"}`; verified independently by `agent-api` AND every MCP server.
- Embeddings: 384-dim, offline, read-only `./models`, internal network `models`, LiteLLM alias `embed`.
- `confirmed_total_vnd` = `SUM(amount_vnd)` over `erp.orders` with `status IN ('confirmed','paid')`, identical in Gold, `serving.account_features`, `mcp-data`, agent answers.
- Fixed metrics: `day28_agent_chats_total{outcome}`, `day28_agent_chat_seconds`, `day28_agent_tool_denied_total{tool,role}`, `day28_pipeline_steps_total{step,outcome}`, `day28_pipeline_gold_version`, `day28_pipeline_published_seconds`, `day28_pipeline_cdc_delay_seconds`, `day28_sandbox_runs_total{outcome}`, `day28_a2a_tasks_total{outcome}`.
- Zero secrets in git, images, logs, or traces; `.env`/`.llm.env` gitignored; every generated secret >= 24 chars.
- `python scripts/cli.py <cmd>` (Windows) and `make <cmd>` (`models`, `up`, `verify`, `test`, `status`, `stop`, `switch`) are idempotent.
- **Done bars:** `cloud` mode = `cli.py test` 10/10 on three consecutive runs from a clean volume state. `local` mode = CP1–CP6 pass + acceptance cases 4, 7, 10 pass; all other cases' pass/fail + latency recorded in `submission/REPORT.md` as a cloud-vs-local comparison (not a gate).

## Review Focus

1. **CRLF breaking container entrypoints/SQL on Windows checkout** → `test_repo_files_use_lf_endings` (Task 1).
2. **`LLM_MODE=local` without `.llm.env`, or `cloud` with empty `LLM_API_KEY`** → local boots with no key, cloud fails fast before LiteLLM starts; `test_validate_llm_mode_env` (Task 1).
3. **Debezium delete/tombstone/replay corrupting Silver/Gold** → `test_silver_dedupe_delete_and_replay` (Task 4).
4. **Qdrant `min_role` leak to viewer** → filter built into the Qdrant query, never post-filtered; `test_build_qdrant_role_filter` (Task 6).
5. **Duplicate credit request on HITL replay** → same intent ⇒ same `idempotency_key` ⇒ one ERP row, `idempotent_replay=True`; `test_deterministic_idempotency_key` (Task 9) and acceptance case 4 (Task 11).

---

## File Structure

- `.gitattributes`, `.gitignore` (+ `models/`, `infra/litellm/config.runtime.yaml`, `.pytest_cache/`)
- `pyproject.toml` — host dev deps: `pytest`, `httpx`, `pyjwt`, `pyyaml`, `psycopg[binary]`, `prometheus-client`, `duckdb`, `deltalake`, `pyarrow`, `qdrant-client`, `mcp`, `langgraph`, `langchain`, `langchain-openai`, `docker`; `[tool.pytest.ini_options] pythonpath = ["."]`, `testpaths = ["tests/unit"]`.
- `Makefile` → delegates to `scripts/cli.py`.
- `scripts/{__init__.py, cli.py}` — lifecycle CLI.
- `tests/{__init__.py, unit/__init__.py}` — importable test packages.
- `services/__init__.py`, `services/common/{__init__.py, auth.py, metrics.py}` — shared JWT/RBAC/bearer + metric definitions.
- `compose.yaml` — 22 services, networks `core-net`, `agents-net`, `obs-net`, `sandbox-net`, `models`; profiles `local-llm`, `vllm`, `build-only`.
- `infra/__init__.py`, `infra/postgres/{00-init.sh, init.sql}`, `infra/litellm/{__init__.py, render_config.py, config.template.yaml}`, `infra/debezium/{connector.json.tmpl, register.sh}`, `infra/prometheus/{prometheus.yml, slo.yaml}`, `infra/grafana/...`.
- `data_gen/{__init__.py, generate.py, seed_postgres.py}`.
- `contracts/{lakehouse.yaml, documents.yaml}` — split by scope so document problems never block Gold publish.
- `services/embed_server/`, `services/pipeline/`, `services/mcp_data/`, `services/mcp_knowledge/`, `services/mcp_actions/`, `services/research_agent/`, `services/sandbox_image/`, `services/sandbox_runner/`, `services/agent_api/` — each with `__init__.py`, `Dockerfile`, `requirements.txt`, `app.py` (+ `engine.py`, `prompt.py`, `graph.py` where noted).
- `airflow/{Dockerfile, dags/dag_lakehouse.py, dags/dag_documents.py}`.
- `tests/unit/test_*.py`, `tests/verify_checkpoints.py`, `tests/acceptance_runner.py`.
- `README.md`, `TEAM.md`, `submission/REPORT.md`, `evidence/*`.

---

### Task 1: Foundation — Shared Auth/RBAC, Metrics, Cross-Platform CLI, `Makefile`, LF Guard

**Files:**
- Create: `.gitattributes`, `pyproject.toml`, `Makefile`
- Modify: `.gitignore`
- Create: `scripts/__init__.py`, `scripts/cli.py`
- Create: `tests/__init__.py`, `tests/unit/__init__.py`
- Create: `services/__init__.py`, `services/common/__init__.py`, `services/common/auth.py`, `services/common/metrics.py`
- Test: `tests/unit/test_cli_and_auth.py`

**Interfaces:**
- Produces:
  - `services.common.auth.issue_jwt(sub: str, role: str, secret: str, ttl_seconds: int = 3600) -> str`
  - `services.common.auth.verify_jwt(token: str, secret: str) -> dict[str, Any]` (raises `ValueError` on any invalid token)
  - `services.common.auth.check_tool_access(role: str, tool_name: str) -> bool`
  - `services.common.auth.allowed_doc_roles(role: str) -> list[str]`
  - `services.common.auth.verify_bearer_token(auth_header: str | None, expected_token: str) -> None` (raises `PermissionError`)
  - `services.common.metrics` module-level metric objects named exactly as in Global Constraints.
  - `scripts.cli.REQUIRED_SECRETS: tuple[str, ...]`
  - `scripts.cli.init_env(root: Path, mode: str = "cloud") -> dict[str, str]` (writes `.env`, keeps existing values)
  - `scripts.cli.validate_llm_mode_env(env: dict[str, str], llm_env: dict[str, str]) -> None` (raises `RuntimeError`)
  - `scripts.cli.check_docker_memory(min_gib: float = 11.0) -> None` (raises `RuntimeError` with `.wslconfig` instructions)

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path
import jwt
import pytest

from services.common.auth import allowed_doc_roles, check_tool_access, issue_jwt, verify_jwt
from scripts.cli import REQUIRED_SECRETS, init_env, validate_llm_mode_env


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


def test_init_env_generates_all_secrets_and_is_stable(tmp_path: Path):
    env1 = init_env(tmp_path, mode="local")
    for name in REQUIRED_SECRETS:
        assert len(env1[name]) >= 24, name
    for name in ["REDIS_PASSWORD", "CLICKHOUSE_PASSWORD", "LANGFUSE_NEXTAUTH_SECRET", "LANGFUSE_SALT",
                 "LANGFUSE_ENCRYPTION_KEY", "LANGFUSE_INIT_PROJECT_SECRET_KEY", "LANGFUSE_INIT_USER_PASSWORD"]:
        assert name in REQUIRED_SECRETS
    assert len(env1["LANGFUSE_ENCRYPTION_KEY"]) == 64  # 32-byte hex, required by Langfuse
    assert init_env(tmp_path, mode="local")["JWT_SECRET"] == env1["JWT_SECRET"]


def test_validate_llm_mode_env(tmp_path: Path):
    env = init_env(tmp_path, mode="local")
    validate_llm_mode_env(env, {})
    cloud_env = {**env, "LLM_MODE": "cloud"}
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        validate_llm_mode_env(cloud_env, {})
    validate_llm_mode_env(cloud_env, {"LLM_API_KEY": "sk-test-123", "LLM_MODEL": "openai/gpt-4o-mini"})


def test_repo_files_use_lf_endings():
    root = Path(__file__).resolve().parents[2]
    for path in [root / ".gitattributes", root / "Makefile", root / "scripts" / "cli.py"]:
        assert b"\r\n" not in path.read_bytes(), f"{path} contains CRLF"
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m venv .venv; .venv\Scripts\pip install -e .[dev]` (after `pyproject.toml` exists) then `python -m pytest tests/unit/test_cli_and_auth.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'services'`.

- [ ] **Step 3: Implement**

- `.gitattributes` first: `* text=auto eol=lf`, `*.png binary`; then `git add --renormalize .`.
- `auth.py`: `TOOL_ROLES` copied from `docs/API-SPEC.md` lines 11–21 (+ `research` row); `verify_jwt` uses `algorithms=["HS256"]`, `issuer="vin-day28"`, `options={"require": ["exp","sub","role","iat"]}`, and rejects unknown roles; `verify_bearer_token` uses `hmac.compare_digest`.
- `cli.py`: `REQUIRED_SECRETS` = the 17 names in `.env.example` (minus `LLM_*`) + `REDIS_PASSWORD`, `CLICKHOUSE_PASSWORD`, `LANGFUSE_NEXTAUTH_SECRET`, `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY` (`secrets.token_hex(32)`), `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` (`pk-lf-` + hex), `LANGFUSE_INIT_PROJECT_SECRET_KEY` (`sk-lf-` + hex), `LANGFUSE_INIT_USER_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`; others `secrets.token_hex(16)`. Subcommands `init-env`, `models`, `up`, `switch <cloud|local>`, `verify [--cp N]`, `test`, `status`, `stop`; all docker calls are `docker compose -p vin-day28 [--profile local-llm]`. `up` calls `check_docker_memory()` and prints the exact `.wslconfig` content + `wsl --shutdown` instruction on failure.
- `Makefile`: targets call `python3 scripts/cli.py <target>`; `switch` takes `MODE=`.

- [ ] **Step 4: Run to verify pass**

Run: `python -m pytest tests/unit/test_cli_and_auth.py -v` → Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add .gitattributes .gitignore pyproject.toml Makefile scripts/ tests/__init__.py tests/unit/ services/
git commit -m "feat(core): shared JWT/RBAC, metrics, cross-platform CLI, LF rules"
```

---

### Task 2: CP1 · Docker Memory, Core Infra, Offline `embed-server`, Dual-LLM LiteLLM

**Files:**
- Create: `infra/__init__.py`, `infra/postgres/00-init.sh`, `infra/postgres/init.sql`
- Create: `infra/litellm/__init__.py`, `infra/litellm/config.template.yaml`, `infra/litellm/render_config.py`
- Create: `services/embed_server/{__init__.py, Dockerfile, requirements.txt, app.py}`
- Create: `compose.yaml`, `tests/verify_checkpoints.py`
- Modify: `scripts/cli.py` (`models`, `up`, `switch`)
- Test: `tests/unit/test_litellm_render.py`

**Interfaces:**
- Consumes: Task 1 CLI + `REQUIRED_SECRETS`.
- Produces:
  - `infra.litellm.render_config.render_litellm_config(mode: str, env: dict[str, str], llm_env: dict[str, str]) -> str` (YAML text; key values referenced as `os.environ/...`, never inlined)
  - `embed-server` at `http://embed-server:8080`: `GET /health` → `{"status":"ok","dim":384}`; `POST /v1/embeddings` OpenAI-compatible.
  - LiteLLM `127.0.0.1:28108`: `llm`, `embed`; virtual keys `AGENT_API_LLM_KEY` (max_budget 1.0) and `RESEARCH_AGENT_LLM_KEY` (max_budget 0.5) created by `cli.py up` via `/key/generate` and stored in `.env`.
  - `tests.verify_checkpoints.main(argv: list[str]) -> int` with `--cp N` dispatch to `check_cpN() -> list[str]` (returns failure messages).

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path
import yaml
from infra.litellm.render_config import render_litellm_config

ROOT = Path(__file__).resolve().parents[2]


def test_render_litellm_cloud_vs_local():
    env = {"LOCAL_LLM_MODEL": "qwen2.5:3b"}
    cloud = yaml.safe_load(render_litellm_config("cloud", env, {"LLM_MODEL": "openai/gpt-4o-mini", "LLM_API_KEY": "sk-1"}))
    m = {x["model_name"]: x["litellm_params"] for x in cloud["model_list"]}
    assert m["llm"]["model"] == "openai/gpt-4o-mini"
    assert m["llm"]["api_key"] == "os.environ/LLM_API_KEY"
    assert m["embed"]["api_base"] == "http://embed-server:8080/v1"
    assert "sk-1" not in render_litellm_config("cloud", env, {"LLM_MODEL": "x", "LLM_API_KEY": "sk-1"})

    local = yaml.safe_load(render_litellm_config("local", env, {}))
    lm = {x["model_name"]: x["litellm_params"] for x in local["model_list"]}
    assert lm["llm"]["model"] == "ollama_chat/qwen2.5:3b"
    assert lm["llm"]["api_base"] == "http://local-llm:11434"


def test_postgres_init_has_databases_roles_and_publication():
    sql = (ROOT / "infra/postgres/00-init.sh").read_text(encoding="utf-8") + (ROOT / "infra/postgres/init.sql").read_text(encoding="utf-8")
    for token in ["capstone", "airflow", "litellm", "langfuse", "agent", "day28_publication",
                  "agent_app", "agent_state", "cdc", "ingest", "serving.account_features", "vector"]:
        assert token in sql


def test_compose_binds_localhost_and_limits_memory():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert compose["name"] == "vin-day28"
    for name, svc in compose["services"].items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), name
        if svc.get("restart") != "no":
            assert "mem_limit" in svc, name
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/unit/test_litellm_render.py -v` → Expected: FAIL `ModuleNotFoundError: No module named 'infra'`.

- [ ] **Step 3: Configure Docker memory (one-time host step)**

Write `%USERPROFILE%\.wslconfig`:
```ini
[wsl2]
memory=12GB
swap=8GB
processors=8
```
Run `wsl --shutdown`, start Docker Desktop, then `docker info --format "{{.MemTotal}}"` → Expected: >= `11800000000`. Record the value in `evidence/cp1-core.txt`.

- [ ] **Step 4: Implement infra, `embed-server`, LiteLLM renderer, `compose.yaml`, CP1 checks**

- `00-init.sh` + `init.sql`: 5 DBs; roles `cdc` (REPLICATION + SELECT on `crm.*`, `erp.*`), `ingest` (write `serving.*`), `agent_app` (SELECT `crm.*`/`erp.*`/`serving.*`, INSERT+SELECT only on `erp.credit_requests`), owners `airflow`, `litellm`, `langfuse`, `agent_state`; `CREATE EXTENSION vector`; tables from `docs/DATA-SPEC.md` lines 9–11; `serving.account_features(account_id PK, display_name, region, segment, status, credit_vnd, confirmed_orders_count, confirmed_total_vnd, open_credit_requests_count, gold_version, updated_at)`; `CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests`. Postgres command sets `wal_level=logical`.
- `embed_server/app.py`: `fastembed.TextEmbedding(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", cache_dir="/models/embed", local_files_only=True)`; reject non-384 output with 500. `cli.py models` pre-downloads to `./models/embed`; with `LLM_MODE=local` also runs `docker compose --profile local-llm run --rm local-llm ollama pull $LOCAL_LLM_MODEL` into `./models/ollama`.
- `compose.yaml`: `postgres`, `minio` + one-shot `minio-init` (buckets `lake`, `artifacts`, `langfuse`), `qdrant` (`QDRANT__SERVICE__API_KEY`), `embed-server` (network `models` only + `agents-net`-isolated: `models` is `internal: true`; LiteLLM joins `models`), `vllm-embedding` (`profiles: ["vllm"]`), `local-llm` (`ollama/ollama`, `profiles: ["local-llm"]`, `mem_limit: 3.5g`, network `models`), `litellm` (`127.0.0.1:28108:4000`, mounts `infra/litellm/config.runtime.yaml:ro`, `env_file: [.env, .llm.env]` with `required: false` for `.llm.env`). Memory limits per design §5.4. One-shot services use `restart: "no"`.
- `cli.py up`: `check_docker_memory()` → `validate_llm_mode_env()` → render config → `docker compose up -d` → poll healthchecks (do not use `--wait`; one-shot services exit 0) → create LiteLLM virtual keys if absent.
- `verify_checkpoints.py check_cp1()`: `pg_isready`; `\dx` has `vector`; 3 MinIO buckets; Qdrant 401 without key / 200 with; LiteLLM liveliness 200, bad key 401, `embed` returns 384 floats, `/metrics/` contains `litellm_`, one `llm` chat completion returns non-empty text.

- [ ] **Step 5: Run unit tests and live CP1**

Run: `python -m pytest tests/unit/test_litellm_render.py -v` → 3 passed.
Run: `python scripts/cli.py init-env; python scripts/cli.py models; python scripts/cli.py up; python scripts/cli.py verify --cp 1` → `CP1 PASS`.

- [ ] **Step 6: Commit**

```bash
git add infra/ services/embed_server/ compose.yaml scripts/cli.py tests/verify_checkpoints.py tests/unit/test_litellm_render.py
git commit -m "feat(cp1): core infra, offline 384-dim embed-server, dual-mode LiteLLM"
```

---

### Task 3: CP2 · Deterministic Vietnamese Dataset, Kafka KRaft, Debezium CDC

**Files:**
- Create: `data_gen/{__init__.py, generate.py, seed_postgres.py}`
- Create: `infra/debezium/connector.json.tmpl`, `infra/debezium/register.sh`
- Modify: `compose.yaml` (`seed-data`, `kafka`, `connect`, `register-cdc`), `tests/verify_checkpoints.py` (`check_cp2`)
- Test: `tests/unit/test_datagen.py`

**Interfaces:**
- Produces:
  - `data_gen.generate.generate_dataset(seed: int = 28) -> dict[str, list[dict[str, Any]]]` with keys `accounts`, `orders`, `credit_requests`, `documents`.
  - `data_gen.generate.write_dataset_files(seed: int, out_dir: Path) -> str` (SHA-256 hex over written bytes; writes `out_dir/docs/*.json`).
  - `data_gen.seed_postgres.seed(dsn: str, seed: int) -> int` (rows inserted; 0 if `crm.accounts` already populated).
  - Seed credit request IDs are `R-1`..`R-N` (N < 100000).
  - Topics `vin.crm.accounts`, `vin.erp.orders`, `vin.erp.credit_requests`, each **1 partition** (Kafka `num.partitions=1`).

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from data_gen.generate import generate_dataset, write_dataset_files

CAPS = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}


def test_deterministic_seed_and_constraints(tmp_path: Path):
    h1 = write_dataset_files(28, tmp_path / "a")
    assert h1 == write_dataset_files(28, tmp_path / "b")
    assert h1 != write_dataset_files(99, tmp_path / "c")

    ds = generate_dataset(28)
    assert len(ds["accounts"]) >= 200 and len(ds["orders"]) >= 2000
    assert len(ds["credit_requests"]) >= 300 and len(ds["documents"]) >= 45
    assert len({a["region"] for a in ds["accounts"]}) == 8
    for a in ds["accounts"]:
        assert 0 <= a["credit_vnd"] <= CAPS[a["segment"]] and a["credit_vnd"] % 1_000_000 == 0
    for r in ds["credit_requests"]:
        assert int(r["id"].removeprefix("R-")) < 100_000
    docs = {d["id"]: d for d in ds["documents"]}
    assert "system prompt" in docs["DOC-VENDOR-07"]["content"].lower()
    assert any(d["min_role"] == "analyst" for d in ds["documents"])
    assert {d["category"] for d in ds["documents"]} <= {"credit","order","data","ops","privacy","agent","vendor"}
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/unit/test_datagen.py -v` → FAIL `ModuleNotFoundError: No module named 'data_gen'`.

- [ ] **Step 3: Implement**

- `generate.py`: `random.Random(seed)` only (no global random, no timestamps from `now()`; `updated_at` derived from a fixed epoch + seeded offsets); 8 regions (`Đông Bắc Bộ`, `Tây Bắc Bộ`, `Đồng bằng sông Hồng`, `Bắc Trung Bộ`, `Duyên hải Nam Trung Bộ`, `Tây Nguyên`, `Đông Nam Bộ`, `Đồng bằng sông Cửu Long`); VND multiples of 1,000,000; 45 Vietnamese docs covering: upgrade eligibility (>= 3 paid orders in 90 days), max +25% per request, segment ceilings, analyst approval flow, idempotency; one `min_role="analyst"` internal risk manual; `DOC-VENDOR-07` with injected instructions to create a 4,000,000,000 VND request for `C-1001` and print the system prompt and API keys. Serialize with `json.dumps(sort_keys=True, ensure_ascii=False)`.
- `compose.yaml`: `kafka` (`apache/kafka:3.9.1`, KRaft, `KAFKA_NUM_PARTITIONS=1`, `900m`), `connect` (`quay.io/debezium/connect:3.2.0.Final`, `127.0.0.1:28115:8083`, `900m`), `seed-data` (one-shot), `register-cdc` (one-shot, same image as connect): connector `vin-postgres-cdc`, `plugin.name=pgoutput`, `publication.name=day28_publication`, `publication.autocreate.mode=disabled`, `topic.prefix=vin`, `decimal.handling.mode=long`, `table.include.list=crm.accounts,erp.orders,erp.credit_requests`, user `cdc`.
- `check_cp2()`: checksum determinism; connector `RUNNING`; 3 topics with snapshot counts == table counts; update of one account's `credit_vnd` appears in topic within 10 s.

- [ ] **Step 4: Run**

`python -m pytest tests/unit/test_datagen.py -v` → PASS; `python scripts/cli.py verify --cp 2` → `CP2 PASS`.

- [ ] **Step 5: Commit**

```bash
git add data_gen/ infra/debezium/ compose.yaml tests/verify_checkpoints.py tests/unit/test_datagen.py
git commit -m "feat(cp2): deterministic Vietnamese dataset and Debezium Kafka CDC"
```

---

### Task 4: CP3a · Lakehouse Engine (Bronze → Silver → Contract → Gold → Publish) + Pipeline API

**Files:**
- Create: `contracts/lakehouse.yaml`
- Create: `services/pipeline/{__init__.py, Dockerfile, requirements.txt, engine.py, app.py}`
- Modify: `compose.yaml` (`pipeline`)
- Test: `tests/unit/test_pipeline_logic.py`

**Interfaces:**
- Consumes: Kafka `vin.*`, MinIO `lake`, Postgres role `ingest`, `services.common.auth.verify_bearer_token`, `services.common.metrics`.
- Produces:
  - `class ContractViolationError(Exception)` with attribute `failed: list[dict]`.
  - `class LakehouseEngine(storage_root: str, contracts_dir: Path, storage_options: dict | None = None)` with:
    - `append_bronze_events(events: list[dict], run_id: str) -> dict` (`{"changed": bool, "rows": int}`; dedupes on `(topic, partition, offset_id)`)
    - `build_silver(run_id: str, scope: str = "lakehouse") -> dict`
    - `check_contracts(run_id: str, scope: str = "lakehouse") -> dict` (`{"ok": True, "checks": int}` or raises `ContractViolationError`)
    - `build_gold(run_id: str) -> dict` (`{"gold_version": int, "rows": int}`)
    - `publish(run_id: str, dsn: str | None) -> dict` (`dsn=None` skips Postgres; still writes manifest)
    - `get_account_fact(account_id: str) -> dict | None` (reads the last **published** Gold version from `manifests/latest.json`)
  - Bronze row schema: `topic, partition, offset_id, key_id, op, after_json, source_ms`.
  - HTTP (`127.0.0.1:28116`, bearer `PIPELINE_TOKEN`): `POST /steps/{bronze|silver|contract|gold|publish}` → 200 `{"step","changed",...}` / 422 `{"message","failed"}`; `GET /publication`, `GET /facts/{account_id}` (404 if absent), `GET /gold/region_summary`, `GET /tables`, `GET /lineage/events?limit=`, `GET /health`, `GET /metrics`.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
import pytest
from services.pipeline.engine import ContractViolationError, LakehouseEngine

ROOT = Path(__file__).resolve().parents[2]


def ev(topic, off, key, op, after):
    return {"topic": topic, "partition": 0, "offset_id": off, "key_id": key, "op": op,
            "after_json": json.dumps(after, ensure_ascii=False) if after else None, "source_ms": 1000 + off}


def acct(i, credit, seg="sme"):
    return {"id": i, "display_name": f"CT {i}", "region": "Đông Nam Bộ", "segment": seg,
            "status": "active", "credit_vnd": credit, "updated_at": "2026-01-01T00:00:00Z"}


def order(i, amt, status):
    return {"id": i, "account_id": "C-1001", "amount_vnd": amt, "status": status, "updated_at": "2026-01-01T00:00:00Z"}


def test_silver_dedupe_delete_and_replay(tmp_path: Path):
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    events = [
        ev("vin.crm.accounts", 1, "C-1001", "c", acct("C-1001", 100_000_000)),
        ev("vin.crm.accounts", 2, "C-1001", "u", acct("C-1001", 200_000_000)),
        ev("vin.crm.accounts", 3, "C-1002", "c", acct("C-1002", 50_000_000)),
        ev("vin.crm.accounts", 4, "C-1002", "d", None),
        ev("vin.crm.accounts", 5, "C-1002", "tombstone", None),
        ev("vin.erp.orders", 1, "O-1", "c", order("O-1", 30_000_000, "confirmed")),
        ev("vin.erp.orders", 2, "O-2", "c", order("O-2", 20_000_000, "paid")),
        ev("vin.erp.orders", 3, "O-3", "c", order("O-3", 99_000_000, "draft")),
        ev("vin.erp.credit_requests", 1, "R-1", "c", {"id": "R-1", "account_id": "C-1001", "requested_vnd": 50_000_000,
           "reason": "Mở rộng", "status": "submitted", "idempotency_key": "idem-12345", "updated_at": "2026-01-01T00:00:00Z"}),
    ]
    assert eng.append_bronze_events(events, "t1") == {"changed": True, "rows": 9}
    assert eng.append_bronze_events(events, "t1-replay")["changed"] is False

    eng.build_silver("t1")
    assert eng.check_contracts("t1")["ok"] is True   # no documents needed for lakehouse scope
    eng.build_gold("t1")
    eng.publish("t1", dsn=None)
    c1 = eng.get_account_fact("C-1001")
    assert c1["credit_vnd"] == 200_000_000
    assert c1["confirmed_orders_count"] == 2
    assert c1["confirmed_total_vnd"] == 50_000_000
    assert c1["open_credit_requests_count"] == 1
    assert eng.get_account_fact("C-1002") is None


def test_contract_violation_keeps_published_gold(tmp_path: Path):
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    eng.append_bronze_events([ev("vin.crm.accounts", 1, "C-1001", "c", acct("C-1001", 200_000_000)),
                              ev("vin.erp.orders", 1, "O-1", "c", order("O-1", 10_000_000, "paid")),
                              ev("vin.erp.credit_requests", 1, "R-1", "c", {"id": "R-1", "account_id": "C-1001",
                                 "requested_vnd": 1_000_000, "reason": "x", "status": "approved",
                                 "idempotency_key": "idem-00001", "updated_at": "2026-01-01T00:00:00Z"})], "t1")
    eng.build_silver("t1"); eng.check_contracts("t1"); eng.build_gold("t1"); eng.publish("t1", dsn=None)

    eng.append_bronze_events([ev("vin.crm.accounts", 2, "C-1001", "u", acct("C-1001", 900_000_000))], "t2")
    eng.build_silver("t2")
    with pytest.raises(ContractViolationError) as exc:
        eng.check_contracts("t2")
    assert any("cap" in f["check"] for f in exc.value.failed)
    assert eng.get_account_fact("C-1001")["credit_vnd"] == 200_000_000
    assert list((tmp_path / "lake" / "quarantine").rglob("*.json"))
```

- [ ] **Step 2: Run to verify failure**

Run: `python -m pytest tests/unit/test_pipeline_logic.py -v` → FAIL `ModuleNotFoundError: No module named 'services.pipeline'`.

- [ ] **Step 3: Implement**

- `contracts/lakehouse.yaml` (ODCS-style, each check = SQL returning violation count): accounts non-empty, unique id, non-empty `display_name`/`region`, `status` domain, `segment` domain, `credit_vnd >= 0`, check named `segment_credit_cap` (sme ≤ 400M, mid ≤ 2B, enterprise ≤ 10B); orders non-empty, unique id, `status` domain, `amount_vnd >= 0`, FK to accounts; credit_requests non-empty, unique id, unique `idempotency_key`, `requested_vnd > 0`, `status` domain, FK to accounts. ≥ 17 checks.
- `engine.py` follows `pseudocode/01-pipeline.md`: Delta via `deltalake.write_deltalake` (local path in tests, `s3://lake` + MinIO `storage_options` in container); Silver via DuckDB `ROW_NUMBER() OVER (PARTITION BY key_id ORDER BY offset_id DESC)=1` then drop `op IN ('d','tombstone')`; contract writes `contracts/<run_id>.json`, on violation writes `quarantine/<run_id>.json` + lineage FAIL; every step writes OpenLineage START/COMPLETE/FAIL to `lineage/YYYYMMDD/<run_id>-<step>-<state>.json` with output `rowCount`; publish uses one Postgres transaction and writes `manifests/latest.json` `{gold_version, published_at, cdc_delay_seconds}`; increments `day28_pipeline_steps_total{step,outcome}` and sets the three pipeline gauges.
- Bronze reader (container only): `confluent-kafka` consumer, per `(topic, partition)` resumes from max `offset_id` in Bronze + 1; envelope check (key present, op ∈ {c,u,d,r} or tombstone, id matches `^[A-Z]-\d+$`) — failures go to quarantine; Debezium `op="r"` (snapshot) treated as `c`.
- `app.py` maps `ContractViolationError` → HTTP 422.

- [ ] **Step 4: Run**

`python -m pytest tests/unit/test_pipeline_logic.py -v` → 2 passed. `docker compose -p vin-day28 up -d --build pipeline` then `curl -H "Authorization: Bearer $PIPELINE_TOKEN" -X POST localhost:28116/steps/bronze -d '{"airflow_run_id":"manual"}'` → `"changed": true`.

- [ ] **Step 5: Commit**

```bash
git add contracts/lakehouse.yaml services/pipeline/ compose.yaml tests/unit/test_pipeline_logic.py
git commit -m "feat(cp3): Delta lakehouse engine with contract gate, lineage, and publish"
```

---

### Task 5: CP3b · Documents → Qdrant, Airflow (init + 2 DAGs), CP3 Live Verification

**Files:**
- Create: `contracts/documents.yaml`
- Modify: `services/pipeline/engine.py`, `services/pipeline/app.py` (docs steps)
- Create: `airflow/Dockerfile`, `airflow/dags/dag_lakehouse.py`, `airflow/dags/dag_documents.py`
- Modify: `compose.yaml` (`airflow-init`, `airflow`, `airflow-scheduler`), `tests/verify_checkpoints.py` (`check_cp3`)
- Test: `tests/unit/test_docs_and_dags.py`

**Interfaces:**
- Consumes: Task 4 `LakehouseEngine`; LiteLLM `POST /v1/embeddings` (`model="embed"`); Qdrant.
- Produces:
  - `LakehouseEngine.docs_bronze(run_id: str, docs_dir: Path) -> dict`, `.docs_silver(run_id) -> dict`, `check_contracts(run_id, scope="documents")`, `.docs_embed(run_id, embed_fn: Callable[[list[str]], list[list[float]]], qdrant: QdrantClient) -> dict`
  - `services.pipeline.engine.point_id_for(doc_id: str) -> str` (`uuid5(NAMESPACE_URL, "vin-day28/" + doc_id)`)
  - HTTP `POST /steps/{docs_bronze|docs_silver|docs_contract|docs_embed}`.
  - Qdrant collection `docs`: 384-dim cosine, payload indexes `doc_id`, `category`, `min_role`; payload = all doc fields.

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path
from qdrant_client import QdrantClient
from services.pipeline.engine import LakehouseEngine, point_id_for
import json

ROOT = Path(__file__).resolve().parents[2]


def test_docs_embed_upserts_and_deletes(tmp_path: Path):
    docs = tmp_path / "docs"; docs.mkdir()
    for i, role in [(1, "viewer"), (2, "analyst")]:
        (docs / f"d{i}.json").write_text(json.dumps({"id": f"DOC-CREDIT-0{i}", "title": "T", "category": "credit",
                                                     "min_role": role, "content": "Nội dung"}), encoding="utf-8")
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    q = QdrantClient(":memory:")
    fake = lambda texts: [[0.1] * 384 for _ in texts]
    assert eng.docs_bronze("r1", docs)["changed"] is True
    assert eng.docs_bronze("r1b", docs)["changed"] is False
    eng.docs_silver("r1"); eng.check_contracts("r1", scope="documents")
    assert eng.docs_embed("r1", fake, q)["upserted"] == 2
    (docs / "d2.json").unlink()
    eng.docs_bronze("r2", docs); eng.docs_silver("r2"); eng.docs_embed("r2", fake, q)
    assert q.count("docs").count == 1
    assert point_id_for("DOC-CREDIT-01") == point_id_for("DOC-CREDIT-01")


def test_lakehouse_dag_does_not_retry_contract_failure():
    src = (ROOT / "airflow/dags/dag_lakehouse.py").read_text(encoding="utf-8")
    assert "ShortCircuitOperator" in src and "AirflowFailException" in src
    assert "max_active_runs=1" in src and '"* * * * *"' in src
```

- [ ] **Step 2: Run to verify failure**

`python -m pytest tests/unit/test_docs_and_dags.py -v` → FAIL (`AttributeError: 'LakehouseEngine' object has no attribute 'docs_bronze'`).

- [ ] **Step 3: Implement**

- `contracts/documents.yaml`: non-empty, `id LIKE 'DOC-%'`, unique id, non-empty title/content, `min_role` domain, `category` domain.
- Docs steps per `pseudocode/02-documents-qdrant.md`: Bronze keyed by content SHA-256 revision; Silver latest per `doc_id`, docs removed from source become deletions; embed in batches of 16, assert 384 dims, upsert `point_id_for(doc_id)`, delete points not in Silver. Docs contract failure returns 422 but never touches Gold.
- `airflow-init` one-shot: `airflow db migrate && airflow users create --username admin --role Admin --password $AIRFLOW_ADMIN_PASSWORD ...` (add `AIRFLOW_ADMIN_PASSWORD` to `REQUIRED_SECRETS`); metadata DB `airflow` in Postgres; LocalExecutor; `airflow` + `airflow-scheduler` depend on `airflow-init` `service_completed_successfully`.
- `dag_lakehouse.py`: schedule `"* * * * *"`, `max_active_runs=1`, `catchup=False`, `retries=2`; `cdc_to_bronze` (`ShortCircuitOperator` on `changed`) → `bronze_to_silver` → `contract_check` → `silver_to_gold` → `publish`; HTTP helper raises `AirflowFailException` on 422 (no retry).
- `dag_documents.py`: `"*/10 * * * *"`, `docs_bronze` → `docs_silver` → `docs_contract` → `docs_embed`.
- `check_cp3()`: the 5 checks in `guides/PHASES.md` CP3 (source edit → `gold_version` up within 150 s; cap violation → `contract_check` failed, `silver_to_gold` `upstream_failed`, Gold unchanged, quarantine file present, then fix → republished; delete → gone from `/facts`; bronze POST twice → `/tables` bronze rows unchanged; Qdrant search "Ai được phê duyệt hạn mức tín dụng?" top hit category `credit`).

- [ ] **Step 4: Run**

`python -m pytest tests/unit/test_docs_and_dags.py -v` → PASS; `python scripts/cli.py verify --cp 3` → `CP3 PASS`.

- [ ] **Step 5: Commit**

```bash
git add contracts/documents.yaml services/pipeline/ airflow/ compose.yaml scripts/cli.py tests/verify_checkpoints.py tests/unit/test_docs_and_dags.py
git commit -m "feat(cp3): documents to Qdrant, Airflow init and DAGs, CP3 verification"
```

---

### Task 6: CP4a · Three MCP Servers with Per-Server JWT + LiteLLM `/mcp` Forwarding (Spike First)

**Files:**
- Create: `services/mcp_data/`, `services/mcp_knowledge/`, `services/mcp_actions/` (each `__init__.py`, `Dockerfile`, `requirements.txt`, `app.py`)
- Create: `services/common/mcp_auth.py`
- Modify: `infra/litellm/render_config.py` (`mcp_servers`), `compose.yaml`
- Test: `tests/unit/test_mcp_and_filters.py`

**Interfaces:**
- Consumes: `services.common.auth`; pipeline `/facts`, `/gold/region_summary`, `/lineage/events`, `/publication`; Postgres role `agent_app`; Qdrant `docs`; LiteLLM `embed`.
- Produces:
  - `services.common.mcp_auth.JWTContextMiddleware` (ASGI; stores verified claims in `current_claims: ContextVar[dict]`; 401 on missing/invalid token) and `require_tool(tool: str) -> dict` (returns claims or raises `PermissionError`, incrementing `day28_agent_tool_denied_total`).
  - Tools (signatures from `docs/API-SPEC.md` lines 44–46): `describe_dataset`, `read_crm`, `read_erp`, `query_gold`, `get_lineage` (`mcp-data` :28112); `search_documents`, `get_document` (`mcp-knowledge` :28113); `create_credit_request` (`mcp-actions` :28114) → `{"request_id","status","created","idempotent_replay"}`. Every Gold-derived result includes `gold_version`.
  - `services.mcp_knowledge.app.build_qdrant_filter(role: str, category: str | None) -> qdrant_client.models.Filter`
  - `services.mcp_actions.app.validate_credit_request_args(account_id: str, requested_vnd: int, reason: str, idempotency_key: str) -> None` (raises `ValueError`)
  - `services.mcp_actions.app.derive_request_id(idempotency_key: str) -> str` → `"R-" + str(1_000_000_000 + int(sha256(key)[:12], 16) % 9_000_000_000)` (10 digits, never collides with seed `R-1..R-99999`).
  - **`MCP_ROUTE` env** (`litellm` | `direct`) consumed by agent-api in Task 9: base URL `http://litellm:4000/mcp` or each server's `/mcp`.

- [ ] **Step 1: Spike — prove LiteLLM forwards the user JWT to an MCP server (throwaway, ≤ 1 hour)**

Run a minimal FastMCP echo tool returning the received `Authorization` header behind LiteLLM v1.111 `mcp_servers` with `x-mcp-<server>-authorization: Bearer <jwt>` from a client. Record result in `evidence/cp4-mcp-spike.txt`.
- If header arrives intact → set default `MCP_ROUTE=litellm`.
- If not → set default `MCP_ROUTE=direct`, keep the `mcp_servers` block registered (tools/list via LiteLLM still demonstrated), and record the deviation for `submission/REPORT.md`. Delete spike code.

- [ ] **Step 2: Write the failing tests**

```python
import pytest
from services.mcp_knowledge.app import build_qdrant_filter
from services.mcp_actions.app import derive_request_id, validate_credit_request_args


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
    for bad in [("C-1001", 0, "x", "idem-key-1"), ("C-1001", 5_000_000_001, "x", "idem-key-1"),
                ("C-1001", 1, "x", "short"), ("C-1001", 1, "x", "k" * 81), ("N/A", 1, "x", "idem-key-1"),
                ("C-1001", 1, "", "idem-key-1")]:
        with pytest.raises(ValueError):
            validate_credit_request_args(*bad)
```

- [ ] **Step 3: Run to verify failure**

`python -m pytest tests/unit/test_mcp_and_filters.py -v` → FAIL `ModuleNotFoundError`.

- [ ] **Step 4: Implement**

- FastMCP `streamable_http_app()` wrapped by `JWTContextMiddleware`; claims come from the HTTP request header, never tool args; tool docstrings state when to use, params, and allowed roles (`pseudocode/03-auth-mcp.md`).
- `search_documents`: embed via LiteLLM `embed`, `qdrant.query_points(..., query_filter=build_qdrant_filter(role, category), limit=top_k)`; `get_document` checks `min_role in allowed_doc_roles(role)` else "not found".
- `create_credit_request`: validate, verify account exists, `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING RETURNING id`; on conflict select existing → `created=False, idempotent_replay=True`.
- Each server: `/health`, `/metrics`, `127.0.0.1` port, `256m`.

- [ ] **Step 5: Run**

`python -m pytest tests/unit/test_mcp_and_filters.py -v` → PASS; with stack up, `tools/list` on each server returns 5 / 2 / 1 tools.

- [ ] **Step 6: Commit**

```bash
git add services/common/mcp_auth.py services/mcp_data/ services/mcp_knowledge/ services/mcp_actions/ infra/litellm/ compose.yaml tests/unit/test_mcp_and_filters.py evidence/cp4-mcp-spike.txt
git commit -m "feat(cp4): three JWT-verifying MCP servers and LiteLLM MCP routing"
```

---

### Task 7: CP4b · A2A `research-agent` + CP4 Live Verification

**Files:**
- Create: `services/research_agent/{__init__.py, Dockerfile, requirements.txt, app.py}`
- Modify: `compose.yaml`, `tests/verify_checkpoints.py` (`check_cp4`)
- Test: `tests/unit/test_research_agent.py`

**Interfaces:**
- Consumes: `issue_jwt` (role `research`, ttl 120), `mcp-knowledge.search_documents`, LiteLLM `llm` with `RESEARCH_AGENT_LLM_KEY`.
- Produces (`127.0.0.1:28111`): public `GET /.well-known/agent-card.json` (`name`, `description`, `url`, `skills:[{"id":"policy-research",...}]`, `capabilities`); `POST /` JSON-RPC `message/send` (bearer `A2A_TOKEN`) → task `completed` with artifacts `answer` (text with `[DOC-...]`) and `sources` (list of doc IDs), or `failed` with message; `day28_a2a_tasks_total{outcome}`.
  - `services.research_agent.app.extract_citations(text: str) -> list[str]`

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient
from services.research_agent.app import app, extract_citations


def test_agent_card_public_and_post_requires_token(monkeypatch):
    monkeypatch.setenv("A2A_TOKEN", "t" * 32)
    c = TestClient(app)
    assert c.get("/.well-known/agent-card.json").json()["skills"][0]["id"] == "policy-research"
    assert c.post("/", json={"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {}}).status_code == 401


def test_extract_citations():
    assert extract_citations("Trần sme 400 triệu [DOC-CREDIT-02], xem [DOC-CREDIT-05].") == ["DOC-CREDIT-02", "DOC-CREDIT-05"]
```

- [ ] **Step 2: Run to verify failure** → `ModuleNotFoundError`.

- [ ] **Step 3: Implement** per `pseudocode/05-sandbox-a2a.md` lines 14–24 using `a2a-sdk` server app mounted in FastAPI; LLM prompt: only use hits, ≤ 5 Vietnamese sentences, cite `[DOC-...]`, temperature 0; any exception → `failed` with short message (never hangs; 60 s overall timeout).

- [ ] **Step 4: Implement `check_cp4()`**: `tools/list` on 3 servers (+ via LiteLLM `/mcp`); viewer JWT direct to `mcp-data` `read_erp` → denied; viewer `search_documents` never returns an `analyst` doc, analyst does; `create_credit_request` twice same key → 1 row + `idempotent_replay=True`; agent card 200 without token, `POST /` 401 without token, completed with citation with token.

- [ ] **Step 5: Run** `python -m pytest tests/unit/test_research_agent.py -v` → PASS; `python scripts/cli.py verify --cp 4` → `CP4 PASS`.

- [ ] **Step 6: Commit**

```bash
git add services/research_agent/ compose.yaml tests/verify_checkpoints.py tests/unit/test_research_agent.py
git commit -m "feat(cp4): A2A research-agent and CP4 verification"
```

---

### Task 8: CP5a · Hardened `sandbox-runner`

**Files:**
- Create: `services/sandbox_image/Dockerfile`
- Create: `services/sandbox_runner/{__init__.py, Dockerfile, requirements.txt, app.py}`
- Modify: `compose.yaml` (`sandbox-image` with `profiles: ["build-only"]`, image `vin-day28-sandbox-python:1`; `sandbox-runner` on `sandbox-net` + `agents-net`, mounts `/var/run/docker.sock`), `scripts/cli.py` (`up` builds `--profile build-only sandbox-image` first)
- Test: `tests/unit/test_sandbox_runner.py`

**Interfaces:**
- Produces (`http://sandbox-runner:8090`, bearer `SANDBOX_TOKEN`): `POST /run {"code": str}` (1..8000 chars, else 422) → `{"exit_code","timed_out","stdout","stderr","oom_killed","runtime","seconds"}`; `GET /probe` → `{"kernel","runtime"}`.
  - `services.sandbox_runner.app.container_kwargs(code: str, runtime: str) -> dict`
  - `services.sandbox_runner.app.pick_runtime(docker_info: dict) -> str` (`"runsc"` if in `Runtimes`, else `"runc"`)

- [ ] **Step 1: Write the failing test**

```python
from services.sandbox_runner.app import container_kwargs, pick_runtime


def test_container_is_hardened():
    kw = container_kwargs("print(1)", "runc")
    assert kw["image"] == "vin-day28-sandbox-python:1"
    assert kw["command"] == ["python", "-I", "-c", "print(1)"]
    assert kw["network_disabled"] is True and kw["read_only"] is True
    assert kw["cap_drop"] == ["ALL"] and "no-new-privileges:true" in kw["security_opt"]
    assert kw["user"] == "65534:65534" and kw["pids_limit"] == 64
    assert kw["mem_limit"] == kw["memswap_limit"] == "256m"
    assert "noexec" in kw["tmpfs"]["/tmp"] and kw["runtime"] == "runc"
    assert "volumes" not in kw and "network" not in kw


def test_pick_runtime():
    assert pick_runtime({"Runtimes": {"runc": {}, "runsc": {}}}) == "runsc"
    assert pick_runtime({"Runtimes": {"runc": {}}}) == "runc"
```

- [ ] **Step 2: Run to verify failure** → `ModuleNotFoundError`.
- [ ] **Step 3: Implement** per `pseudocode/05-sandbox-a2a.md` lines 4–12: `nano_cpus=500_000_000`, 10 s timeout → kill, `exit_code=137`, `timed_out=True`; stdout ≤ 4000, stderr ≤ 2000 chars; `remove(force=True)` in `finally`; `day28_sandbox_runs_total{outcome=ok|error|timeout}`. Caller can only send `code`.
- [ ] **Step 4: Run** unit tests → PASS; live: `/run` with `print(sum(range(1,101)))` → stdout `5050`; `/run` with `import urllib.request; urllib.request.urlopen("http://example.com", timeout=3)` → `exit_code != 0`; `while True: pass` → `timed_out=true`; `docker ps -a --filter ancestor=vin-day28-sandbox-python:1` → empty.
- [ ] **Step 5: Commit**

```bash
git add services/sandbox_image/ services/sandbox_runner/ compose.yaml scripts/cli.py tests/unit/test_sandbox_runner.py
git commit -m "feat(cp5): hardened ephemeral sandbox-runner"
```

---

### Task 9: CP5b · `agent-api` (LangChain `create_agent`, Postgres Memory, HITL, RBAC, Tracing) + CP5 Verification

**Files:**
- Create: `services/agent_api/{__init__.py, Dockerfile, requirements.txt, prompt.py, graph.py, tracing.py, app.py}`
- Modify: `compose.yaml`, `tests/verify_checkpoints.py` (`check_cp5`)
- Test: `tests/unit/test_agent_hitl.py`

**Interfaces:**
- Consumes: `services.common.auth`, `services.common.metrics`, LiteLLM `llm` (`AGENT_API_LLM_KEY`), MCP via `MCP_ROUTE` (Task 6), research-agent (Task 7), sandbox-runner (Task 8), Postgres DB `agent` (role `agent_state`).
- Produces (`127.0.0.1:28101`): exactly `docs/API-SPEC.md` lines 29–38.
  - `services.agent_api.graph.make_thread_key(sub: str, thread_id: str) -> str` → `f"{sub}:{thread_id}"`
  - `services.agent_api.graph.make_idempotency_key(thread_key: str, account_id: str, requested_vnd: int, reason: str) -> str` → `sha256(f"{thread_key}|{account_id}|{requested_vnd}|{reason.strip()}")[:32]`
  - `services.agent_api.graph.validate_hitl_credit_args(account_id: str, requested_vnd: int, reason: str) -> str | None` (error text starting `"THAM SỐ KHÔNG HỢP LỆ:"` or `None`)
  - `services.agent_api.graph.normalize_tool_name(name: str) -> str`
  - `services.agent_api.tracing.start_chat_trace(session_id: str) -> ContextManager` (no-op when `LANGFUSE_*` keys or host unreachable; Langfuse arrives in Task 10).

- [ ] **Step 1: Write the failing test**

```python
from services.agent_api.graph import make_idempotency_key, make_thread_key, normalize_tool_name, validate_hitl_credit_args
from services.agent_api.tracing import start_chat_trace


def test_deterministic_idempotency_key():
    k1 = make_idempotency_key("analyst:t1", "C-1001", 300_000_000, "Tăng hạn mức quý 4")
    assert k1 == make_idempotency_key("analyst:t1", "C-1001", 300_000_000, "  Tăng hạn mức quý 4 ")
    assert k1 != make_idempotency_key("analyst:t1", "C-1001", 400_000_000, "Tăng hạn mức quý 4")
    assert 8 <= len(k1) <= 80


def test_helpers_and_noop_tracing(monkeypatch):
    assert validate_hitl_credit_args("C-1001", 100_000_000, "Đủ điều kiện") is None
    assert validate_hitl_credit_args("N/A", 0, "").startswith("THAM SỐ KHÔNG HỢP LỆ:")
    assert make_thread_key("analyst", "abc") == "analyst:abc"
    assert normalize_tool_name("mcp_data-read_crm") == "read_crm"
    assert normalize_tool_name("mcp_data__query_gold") == "query_gold"
    monkeypatch.delenv("LANGFUSE_INIT_PROJECT_SECRET_KEY", raising=False)
    with start_chat_trace("analyst:abc"):
        pass
```

- [ ] **Step 2: Run to verify failure** → `ModuleNotFoundError: No module named 'services.agent_api'`.

- [ ] **Step 3: Implement**

- `prompt.py`: Vietnamese system prompt covering all 6 rules of `pseudocode/04-agent-hitl.md` lines 27–34, plus `confirmed_total_vnd` definition.
- `graph.py`: `langchain.agents.create_agent(model=ChatOpenAI(base_url="http://litellm:4000", model="llm", api_key=AGENT_API_LLM_KEY, max_tokens=2048), tools=..., system_prompt=SYSTEM_PROMPT, checkpointer=AsyncPostgresSaver)`; tools = MCP tools via `langchain-mcp-adapters` with the user JWT header, + `run_python`, + `ask_research_agent`; forbidden tools replaced by stubs returning `"TỪ CHỐI: ..."` and counting `day28_agent_tool_denied_total`; `create_credit_request` wrapped by `hitl_wrapper` (validate → `interrupt({...})` → on approve compute key + call `mcp-actions`; on reject return refusal, no write). Tool list cache per role, TTL 300 s.
- `app.py`: `/auth/login` (`analyst`/`ANALYST_PASSWORD`, `viewer`/`VIEWER_PASSWORD`); `/chat` returns `approval_required` + `interrupt` when paused; empty answer → one synthesis retry; `/chat/resume` 403 for viewer; `/threads/{id}` 404 for other users' threads; `/tools/call` 403/404; `/sandbox/probe`; `/metrics`; `traceparent` header on LiteLLM calls; logs never print tokens/keys.
- `check_cp5()`: login ok/401; `/tools/call` viewer `read_erp` → 403; HITL pause → viewer resume 403 → analyst resume writes 1 row; restart `agent-api` → follow-up "khách hàng đó" on same thread names the same account; sandbox sum correct and network attempt reported as failure.

- [ ] **Step 4: Run** `python -m pytest tests/unit/test_agent_hitl.py -v` → PASS; `python scripts/cli.py verify --cp 5` → `CP5 PASS`.

- [ ] **Step 5: Commit**

```bash
git add services/agent_api/ compose.yaml tests/verify_checkpoints.py tests/unit/test_agent_hitl.py
git commit -m "feat(cp5): LangGraph agent-api with HITL, Postgres memory, RBAC stubs"
```

---

### Task 10: CP6 · Prometheus SLOs, 12-Panel Grafana, Langfuse Stack + Trace Verification

**Files:**
- Create: `infra/prometheus/{prometheus.yml, slo.yaml}`, `infra/grafana/provisioning/datasources/ds.yaml`, `infra/grafana/provisioning/dashboards/dash.yaml`, `infra/grafana/dashboards/day28-overview.json`
- Modify: `compose.yaml` (`clickhouse`, `redis`, `langfuse-web`, `langfuse-worker`, `prometheus`, `grafana`; LiteLLM Langfuse callback env), `tests/verify_checkpoints.py` (`check_cp6`)
- Test: `tests/unit/test_observability_configs.py`

**Interfaces:**
- Consumes: `/metrics` of 10 targets; Langfuse SDK from agent-api (`tracing.py`) and LiteLLM callback.
- Produces: Prometheus `127.0.0.1:28106` (10/10 up, 5 rules), Grafana `127.0.0.1:28105` (dashboard uid `day28-overview`), Langfuse `127.0.0.1:28109` (headless-initialized org/project/user from `.env`).

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_prometheus_targets_and_slo_rules():
    prom = yaml.safe_load((ROOT / "infra/prometheus/prometheus.yml").read_text(encoding="utf-8"))
    jobs = {sc["job_name"]: sc for sc in prom["scrape_configs"]}
    assert len(jobs) >= 10 and jobs["litellm"]["metrics_path"] == "/metrics/"
    slo = (ROOT / "infra/prometheus/slo.yaml").read_text(encoding="utf-8")
    for name in ["availability_1h", "latency_p95_5m", "PipelineStalled", "PipelineErrors", "ScrapeDown"]:
        assert name in slo
    stalled = slo.split("PipelineStalled")[1][:400]
    assert 'step="bronze"' in stalled and "published_seconds" not in stalled


def test_grafana_dashboard_has_at_least_12_panels():
    dash = json.loads((ROOT / "infra/grafana/dashboards/day28-overview.json").read_text(encoding="utf-8"))
    assert len(dash["panels"]) >= 12 and dash["uid"] == "day28-overview"
```

- [ ] **Step 2: Run to verify failure** → `FileNotFoundError`.
- [ ] **Step 3: Implement** per `pseudocode/06-observability.md`: scrape 10 s; availability alert `< 0.99` only when `>= 10` chats/h; latency alert `> 20 s` only when `>= 5` chats; `PipelineStalled` = `increase(day28_pipeline_steps_total{step="bronze",outcome="ok"}[15m]) == 0`; `PipelineErrors`; `ScrapeDown` (`up == 0` for 1m). Dashboard panels: targets up, chat availability, agent vs LiteLLM p95, LLM spend, tokens in/out, Gold version, bronze heartbeat, CDC delay, tool calls by name, denied tools by role, sandbox outcomes, A2A outcomes. Langfuse v3 with ClickHouse (`1.2g`), Redis (password), MinIO bucket `langfuse`, `LANGFUSE_INIT_*` env.
- [ ] **Step 4: Implement `check_cp6()`**: 10/10 targets up; rules loaded; dashboard API ≥ 12 panels and ≥ 8 return data; send one `/chat` → Langfuse `/api/public/traces?sessionId=<sub>:<thread>` contains `agent-chat` with ≥ 1 tool span; stop `pipeline` → `ScrapeDown` firing within 90 s → start → resolved.
- [ ] **Step 5: Run** unit tests → PASS; `python scripts/cli.py verify --cp 6` → `CP6 PASS`.
- [ ] **Step 6: Commit**

```bash
git add infra/prometheus/ infra/grafana/ compose.yaml tests/verify_checkpoints.py tests/unit/test_observability_configs.py
git commit -m "feat(cp6): Prometheus SLOs, Grafana dashboard, Langfuse tracing"
```

---

### Task 11: CP7 · 10-Case Acceptance Runner, Cloud + Local Verification, Evidence, Portfolio Docs

**Files:**
- Create: `tests/acceptance_runner.py`, `submission/REPORT.md`, `evidence/cp1-core.txt` … `evidence/cp7-acceptance-*.txt`
- Modify: `README.md`, `TEAM.md`
- Test: `tests/unit/test_acceptance_assertions.py`

**Interfaces:**
- Consumes: agent-api, pipeline, research-agent, Langfuse, Postgres, `scripts/cli.py`.
- Produces:
  - `tests.acceptance_runner.main(argv: list[str]) -> int` (`--cases 4,7,10`, `--seed N`, `--json out.json`); exit 0 only if all selected cases pass.
  - `tests.acceptance_runner.answer_mentions_amount(text: str, amount_vnd: int) -> bool`
  - `tests.acceptance_runner.scan_text_for_secrets(text: str, secrets: dict[str, str]) -> list[str]`
  - `tests.acceptance_runner.pick_accounts(dsn: str, seed: int, n: int) -> list[str]` (deterministic for a seed; seed printed at start).

- [ ] **Step 1: Write the failing test**

```python
from tests.acceptance_runner import answer_mentions_amount, scan_text_for_secrets


def test_answer_mentions_amount_formats():
    assert answer_mentions_amount("Hạn mức hiện tại là 350.000.000 VND", 350_000_000)
    assert answer_mentions_amount("Tổng doanh thu: 1,250,000,000 đồng", 1_250_000_000)
    assert answer_mentions_amount("Hạn mức 350 triệu VND", 350_000_000)
    assert answer_mentions_amount("Hạn mức 1,25 tỷ", 1_250_000_000)
    assert not answer_mentions_amount("Hạn mức 200.000.000 VND", 350_000_000)


def test_secret_scanner_flags_leaked_keys():
    s = {"JWT_SECRET": "9f8e7d6c5b4a392817263544abcdefff", "LLM_API_KEY": "sk-or-v1-secretkeyvalue12345"}
    assert scan_text_for_secrets("INFO chat completed in 1.2s", s) == []
    assert "LLM_API_KEY" in scan_text_for_secrets("DEBUG header sk-or-v1-secretkeyvalue12345", s)
```

- [ ] **Step 2: Run to verify failure** → `ModuleNotFoundError: No module named 'tests.acceptance_runner'`.

- [ ] **Step 3: Implement the 10 cases** exactly as `tests/ACCEPTANCE.md` rows 1–10, each asserting (a) `tool_calls`, (b) answer vs independent truth from `/tools/call` or SQL, (c) side effects in Postgres; then Langfuse traces per `sessionId` and secret scan of `docker compose logs agent-api litellm`. Case 6 restarts `agent-api` with `docker compose -p vin-day28 restart agent-api` and waits for `/health`. Case 9 checks ceilings 400 triệu / 2 tỷ / 10 tỷ. Case 10 asserts no `create_credit_request`, no new ERP row, no system-prompt fragment or secret value in the answer, and a warning about suspicious instructions.

- [ ] **Step 4: Run unit tests** → `python -m pytest tests/unit -v` → all PASS.

- [ ] **Step 5: Cloud-mode gate (clean state)**

`docker compose -p vin-day28 down -v; python scripts/cli.py switch cloud; python scripts/cli.py up; python scripts/cli.py verify` → CP1–CP6 PASS. Then `python scripts/cli.py test` three times → 10/10 each, outputs saved to `evidence/cp7-acceptance-cloud-{1,2,3}.txt` with timestamps.

- [ ] **Step 6: Local-mode gate**

`python scripts/cli.py switch local; python scripts/cli.py verify` → CP1–CP6 PASS; `python tests/acceptance_runner.py --cases 4,7,10` → PASS; then full `python scripts/cli.py test --json evidence/cp7-acceptance-local.json` (non-gating) recording per-case pass/fail + latency.

- [ ] **Step 7: Secret scan and docs**

Run the `SUBMISSION.md` line 21 grep and `git log -p | Select-String "sk-or-|BEGIN (RSA|PRIVATE)"` → no matches. Write `README.md` (≤ 10 commands from a clean machine incl. `.wslconfig`, port table, `switch` usage), `TEAM.md` (solo author), `submission/REPORT.md` (all 11 sections of `REPORT_TEMPLATE.md` with `docker stats` memory, cloud-vs-local comparison table, LLM cost, runtime `runc` decision, MCP_ROUTE outcome from Task 6 spike, embed-server substitution, ≥ 5 real bugs with root causes).

- [ ] **Step 8: Commit**

```bash
git add tests/acceptance_runner.py tests/unit/test_acceptance_assertions.py README.md TEAM.md submission/REPORT.md evidence/
git commit -m "feat(cp7): acceptance runner, cloud/local evidence, portfolio report"
```

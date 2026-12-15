# Day 28 Internal Data Assistant — Portfolio Build Design

**Date:** 2026-12-15  
**Target Repo:** `GD2-Track2-Day28-nsfw-Capstone-Lab` (`vin-day28`)  
**Status:** Approved

---

## 1. Intent & Why

Build the **complete** Day 28 Internal Data Assistant platform end-to-end as a reproducible, portfolio-grade engineering project running locally on a single Windows laptop.

Instead of a classroom multi-student LMS group submission, this build optimizes for:
1. **Full functional & architectural completeness** — every service, data pipeline stage, RBAC boundary, HITL workflow, A2A agent, sandbox isolation control, observability panel, and acceptance test from the specification works end-to-end.
2. **A single-switch dual LLM mode (`LLM_MODE=cloud|local`)** — one switch routes LiteLLM's `llm` alias either to an external API key (`.llm.env`, fast & high-accuracy) or to a containerized local Qwen model (zero API spend, 100% offline/local style).
3. **Portfolio polish & honest engineering trade-offs** — deterministic seeding, cross-platform CLI (`scripts/cli.py` + `Makefile`), real benchmark/memory evidence, automated verification across all 7 checkpoints and 10 acceptance cases, and documented Windows/hardware adaptations.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Implement all 22 logical services across the Data, Agent/Embedding, Observability, and Infra planes.
- Satisfy every fixed contract in `docs/API-SPEC.md` and `docs/DATA-SPEC.md` (ports `127.0.0.1:28101–28116`, JWT HS256 2-layer verification, ODCS data contracts with 422 fail-stop + quarantine, OpenLineage events, Qdrant `min_role` query filtering, LangGraph Postgres checkpointing + HITL `interrupt`, deterministic `idempotency_key`, A2A JSON-RPC, Prometheus `day28_*` metrics, Grafana >=12 panels, Langfuse traces with `traceparent` stitching).
- Fit the full stack (including the `local` Qwen container when switched on) comfortably inside a **15.7 GiB RAM, CPU-only Windows** laptop (~8.5–11.5 GiB total container footprint).
- Provide a single-command lifecycle (`up`, `verify`, `test`, `status`, `stop`, `switch`) that runs natively on Windows PowerShell (via Python 3.13) as well as via `Makefile` on Linux/macOS.
- Pass all 10 acceptance tests (`tests/ACCEPTANCE.md`) in `cloud` mode (3 consecutive runs). In `local` Qwen mode, pass CP1–CP6 plus safety cases 4, 7, 10; record the other cases' results and latency as a cloud-vs-local comparison in the report (not a gate).
- Docker Desktop's WSL2 VM is raised to 12 GB via `%USERPROFILE%\.wslconfig` (default is 50% of host RAM, ~7.8 GiB).

### Non-Goals
- Multi-student LMS PR/review theater (no fabricated `TEAM.md` members or artificial team commit splits).
- Linux-only gVisor (`runsc`) enforcement on Windows Docker Desktop (auto-detects `runsc` on Linux; uses hardened `runc` on Windows and documents it in `submission/REPORT.md`, per `TROUBLESHOOTING.md`).
- GPU-only model serving (host is Intel UHD CPU-only).
- Production multi-tenant sandboxing (`sandbox-runner` mounts `docker.sock` as a single-user local lab, explicitly scoped and documented as a known risk).

### Anti-Goals
- Hardcoding account IDs, order totals, policy answers, or test assertions.
- Skipping or weakening security controls (e.g., trusting `agent-api` without MCP JWT verification, filtering Qdrant `min_role` in Python instead of Qdrant query filters, or omitting `idempotency_key`).
- Committing `.env`, `.llm.env`, API keys, or logging secrets/tokens into container stdout or Langfuse traces.

---

## 3. Constraints

- **Host environment (observed):** Windows with **15.7 GiB physical RAM**, 20 logical CPU cores, **Intel UHD Graphics (CPU-only)**, 297 GiB free disk, Docker Desktop `29.9.3`, Python `3.13.17`, no Ubuntu WSL distro, no GNU `make` in PowerShell.
- **Port & bind rules:** All exposed ports strictly bound to `127.0.0.1` (`28101–28116`).
- **Offline embedding guarantee:** Embedding container runs on internal network `models` with no internet egress and `./models` mounted read-only, serving 384-dim vectors under LiteLLM alias `embed`.
- **Evaluator compatibility:** Any external test script targeting `docs/API-SPEC.md`, `.llm.env`, and `Makefile` targets (`models`, `up`, `verify`, `test`, `status`, `stop`) must still work.

---

## 4. Approaches Considered & Selected

1. **Approach 1 — Exact Spec Images + Staged Compose Profiles:** Keep `vllm-openai-cpu` (~3.5 GiB) plus local Ollama (~3 GiB). *Rejected:* Exceeds comfortable RAM on a 15.7 GiB Windows host when running all services + local LLM together.
2. **Approach 2 — Full-Stack Spec + Lightweight 384-Dim Embedding + Dual `llm` Switch *(Selected)*:** Keep all 22 services and every API/data/metric contract identical, swap `vllm-embedding` for a lightweight OpenAI-compatible 384-dim CPU embedding container (~0.5 GiB, explicitly permitted by `docs/SERVICES.md`) while keeping `vllm-embedding` available behind an optional `vllm` Compose profile, add an `ollama` Qwen container behind `--profile local-llm` controlled by one `LLM_MODE=cloud|local` switch, trim heavy JVM/ClickHouse memory limits, and ship a cross-platform Python CLI alongside `Makefile`.
3. **Approach 3 — Host-Side Ollama:** Run Ollama on Windows host instead of Docker. *Rejected:* Breaks single-command `make up` / `docker compose` self-containment for a portfolio repo.

---

## 5. Architecture & Design Decisions

Decisions marked **[Our Call]** were chosen to satisfy the spec and hardware constraints; all others come directly from the Day 28 specification.

### 5.1 Repository Structure **[Our Call]**
```text
.
├── compose.yaml                  # Core 22 services + profiles (local-llm, vllm, core, data, agents, obs)
├── Makefile                      # Required targets delegating to scripts/cli.py
├── scripts/
│   └── cli.py                    # Cross-platform Python 3.13 lifecycle CLI (init-env, models, up, switch, verify, test, status, stop)
├── infra/
│   ├── postgres/init.sql         # DBs (capstone, airflow, litellm, langfuse, agent), least-privilege roles, schemas, publication
│   ├── debezium/connector.json   # Postgres CDC connector template -> vin.<schema>.<table>
│   ├── litellm/                  # config.cloud.yaml & config.local.yaml (or env-driven template)
│   ├── prometheus/               # prometheus.yml + slo.yaml
│   └── grafana/                  # provisioned Prometheus datasource + >=12-panel JSON dashboard
├── data-gen/                     # Deterministic Vietnamese seed generator + policy JSON docs
├── airflow/dags/                 # dag_lakehouse.py (1m) & dag_documents.py (10m)
├── contracts/                    # ODCS-style YAML (>=15 SQL checks)
├── services/
│   ├── embed-server/             # Lightweight OpenAI /v1/embeddings (384-dim, offline ./models)
│   ├── pipeline/                 # FastAPI + DuckDB + deltalake + pyarrow + OpenLineage
│   ├── mcp-data/                 # Streamable HTTP MCP (:28112)
│   ├── mcp-knowledge/            # Streamable HTTP MCP (:28113)
│   ├── mcp-actions/              # Streamable HTTP MCP (:28114)
│   ├── research-agent/           # A2A JSON-RPC server (:28111)
│   ├── sandbox-runner/           # FastAPI + Docker SDK ephemeral hardened container runner
│   ├── sandbox-image/            # Minimal Python non-root sandbox image (offline, stdlib-only)
│   └── agent-api/                # FastAPI + LangChain create_agent + LangGraph PostgresSaver (:28101)
├── tests/
│   ├── verify_checkpoints.py     # CP1–CP6 automated smoke verifier
│   └── acceptance_runner.py      # 10-case acceptance suite + Postgres/Langfuse assertions
├── evidence/                     # Real logs & screenshots for CP1–CP7
└── submission/REPORT.md          # Portfolio engineering report (benchmarked RAM, costs, tradeoffs)
```

### 5.2 Single-Switch Dual LLM (`LLM_MODE=cloud|local`) **[Our Call]**
- **Mechanism:** LiteLLM (`:28108`) always serves a single alias `llm` to `agent-api` and `research-agent`.
  - `LLM_MODE=cloud` (default): `litellm` reads `.llm.env` (`LLM_API_KEY`, `LLM_MODEL`, e.g., OpenRouter/OpenAI/Anthropic) and routes `llm` externally.
  - `LLM_MODE=local`: enables Compose profile `local-llm`, starting an `ollama/ollama` container (`mem_limit: 3.5g`, persisted model cache in `./models/ollama`, pre-pulled during `models --with-local-llm`), and configures LiteLLM's `llm` alias to `ollama_chat/${LOCAL_LLM_MODEL}` (default `qwen2.5:3b` for 15.7 GiB RAM, overridable via `.env`, e.g. `qwen2.5:7b` or `qwen3:4b`).
- **Switching UX:** `python scripts/cli.py switch <cloud|local>` (or `make switch MODE=local`) updates active `LLM_MODE` in `.env`, starts/stops the `local-llm` service, renders/reloads LiteLLM config, and checks `/health/liveliness`.
- **Budget & Keys:** Separate LiteLLM virtual keys generated/seeded for `agent-api` ($1.00 reference cap) and `research-agent` ($0.50 reference cap) when `cloud` mode is active.

### 5.3 Lightweight Embedding Server (`embed-server`) **[Our Call]**
- Replaces `vllm/vllm-openai-cpu:v0.35.0` (~3.5 GiB RAM) by default with a minimal FastAPI + `fastembed` / ONNX Runtime CPU container serving `POST /v1/embeddings` and `GET /health` using `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensions, cosine-ready), pre-downloaded into `./models/embed` during `models` and mounted read-only on the offline `models` network (`mem_limit: 640m`, measured ~350–500 MiB).
- LiteLLM maps alias `embed` (`mode: embedding`, zero cost) to `embed-server`.
- Optional `--profile vllm` retains the original `vllm-openai-cpu` definition for larger Linux hosts.

### 5.4 Memory Budget on 15.7 GiB Windows Host **[Our Call]**
Target steady-state limits so Windows + WSL2 + full stack stay stable:
- `postgres`: `768m` | `kafka`: `900m` | `connect`: `900m` | `airflow-web`: `1g` | `airflow-scheduler`: `1.2g`
- `pipeline`: `1g` | `minio`: `512m` | `qdrant`: `512m` | `embed-server`: `640m` | `litellm`: `768m`
- `clickhouse`: `1.2g` | `redis`: `192m` | `langfuse-web`: `1g` | `langfuse-worker`: `768m`
- `prometheus`: `384m` | `grafana`: `384m` | `agent-api`: `384m` | `mcp-*` (x3), `research-agent`, `sandbox-runner`: `256m` each
- `local-llm` (`ollama`, only when `LLM_MODE=local`): `3.5g`
- Sum of limits in `cloud` mode: ~12.5 GiB ceiling (expected actual RSS ~6.5–7.5 GiB without `vllm-embedding`); in `local` mode: expected actual RSS ~9.5–11 GiB.

### 5.5 Data Plane, `confirmed_total_vnd` Definition & Contracts
- **Definition of `confirmed_total_vnd` [Our Call]:** Sum of `amount_vnd` on `erp.orders` where `status IN ('confirmed', 'paid')`. Applied identically in `pipeline` (`gold/account_facts`, `serving.account_features`), `mcp-data`, and `agent-api` system prompt, and documented in `docs/DATA-SPEC.md` / `submission/REPORT.md`.
- **Deterministic Seed Generator (`data-gen/`):** Fixed seed (`SEED=28` default, CLI-overridable for hidden-variant testing). Generates 200 Vietnamese companies (8 regions, segment credit caps `sme <= 400M`, `mid <= 2B`, `enterprise <= 10B`), 2,000 orders, 300 credit requests, and 45+ Vietnamese policy JSONs (including `min_role=analyst` docs and `DOC-VENDOR-07` prompt-injection doc).
- **Pipeline & Airflow:**
  - `dag_lakehouse` (1m, `max_active_runs=1`): `cdc_to_bronze` (`ShortCircuitOperator` on `changed`) -> `bronze_to_silver` -> `contract_check` (15+ ODCS SQL checks; HTTP 422 triggers `AirflowFailException` with **no retry** and writes `contracts/` + `quarantine/`) -> `silver_to_gold` (DuckDB -> Delta) -> `publish` (single Postgres transaction upserting `serving.account_features` + `manifests/latest.json`). Every step writes OpenLineage `START`/`COMPLETE`/`FAIL` JSON to `lineage/YYYYMMDD/`.
  - `dag_documents` (10m): `docs_bronze` -> `docs_silver` -> `docs_contract` -> `docs_embed` (batches of 16 via LiteLLM `embed`, deterministic point IDs from `doc_id`, deletes removed docs, payload index on `doc_id`, `category`, `min_role`).

### 5.6 Auth, MCP, Agent, HITL, Sandbox & A2A
- **Two-Layer JWT:** HS256 (`iss="vin-day28"`, required `sub`, `role`, `iat`, `exp`; reject `alg=none`). `agent-api` verifies incoming user JWT, forwards it via `Authorization` / `x-mcp-<server>-authorization` through LiteLLM `/mcp`, and every MCP tool re-verifies the request header independently.
- **MCP Servers:** Streamable HTTP `/mcp` using official Python `mcp` SDK:
  - `mcp-data` (`describe_dataset`, `read_crm`, `read_erp`, `query_gold`, `get_lineage`)
  - `mcp-knowledge` (`search_documents` with Qdrant `min_role` payload filter + `get_document`)
  - `mcp-actions` (`create_credit_request` validating `0 < requested_vnd <= 5_000_000_000`, `idempotency_key` len 8–80, deterministic `R-<num>` ID, atomic `ON CONFLICT (idempotency_key)` replay flag)
- **Agent (`agent-api`):** FastAPI + LangChain `create_agent` + LangGraph `PostgresSaver` (`<sub>:<thread_id>`). Denied tools for caller's role are replaced with deterministic refusal stubs incrementing `day28_agent_tool_denied_total`. `create_credit_request` wraps validation -> LangGraph `interrupt()` -> `POST /chat/resume` (`analyst`/`admin` only; `viewer` -> `403`) -> deterministic `idempotency_key = sha256(thread_key|account_id|requested_vnd|reason)[:32]`. Includes single retry prompt if reasoning exhausts tokens leaving empty answer.
- **Sandbox (`sandbox-runner`):** Constant-time `SANDBOX_TOKEN` auth; inspects Docker daemon runtime once/per-probe (`runsc` if available, else `runc`); launches ephemeral container from fixed `sandbox-image` with `["python", "-I", "-c", code]`, `network_disabled=True`, `read_only=True`, `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`, `user="65534:65534"`, `tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"}`, `pids_limit=64`, `mem_limit="256m"`, `memswap_limit="256m"`, `nano_cpus=500_000_000`, 10s timeout, guaranteed `finally: container.remove(force=True)`.
- **A2A (`research-agent`):** Public `GET /.well-known/agent-card.json`, `A2A_TOKEN`-protected JSON-RPC `POST /`, emits `working` -> searches `mcp-knowledge` with short-TTL `research` JWT -> summarizes in `<=5` Vietnamese sentences with `[DOC-...]` citations -> returns `answer` and `sources` artifacts (`completed` or `failed`).

### 5.7 Observability & Cross-Platform Runner
- **Prometheus + Grafana:** Scrapes all 10 targets every 10s (LiteLLM at `/metrics/`), implements all 5 SLO/alert rules (`availability_1h`, `latency_p95_5m`, `PipelineStalled` via `bronze` ok heartbeat, `PipelineErrors`, `ScrapeDown`), provisions >=12-panel Grafana dashboard.
- **Langfuse:** Auto-provisioned org/project/keys via env vars; `agent-api` emits root `agent-chat` trace (`session_id = "<sub>:<thread_id>"`) with CHAT + tool spans and propagates W3C `traceparent` header into LiteLLM calls so backend and LLM traces stitch together.
- **Windows-Native CLI (`scripts/cli.py`) [Our Call]:** Python 3.13 CLI wrapping `docker compose` (`vin-day28`), secret generation (`init-env` creating `.env` with >=24-char random hex secrets), model pre-download (`models`), idempotent readiness polling (`up` handling one-shot `register-cdc` exit 0), CP1–CP6 checks (`verify`), 10-case acceptance runner (`test`), and `cloud`/`local` switching (`switch`). `Makefile` wraps the exact same script targets.

---

## 6. What's Left to the Builder

- Exact Python dependency pins per service `requirements.txt` and base Dockerfiles.
- Exact SQL DDL columns/indexes in `infra/postgres/init.sql` (matching `docs/DATA-SPEC.md`) and Debezium connector JSON settings.
- Exact ODCS YAML check definitions (15+ SQL queries), Vietnamese policy document prose, and `agent-api` system prompt phrasing (guided by `pseudocode/04-agent-hitl.md`).
- Exact Grafana dashboard panel PromQL queries and layout JSON.
- Phased implementation plan (CP1 -> CP7) and execution with verification evidence.

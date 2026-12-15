# Day 28 Portfolio Lab — 3-Agent Parallel Execution Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (per lane) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **Each agent reads this document AND the base plan** (`2026-12-15-day28-portfolio-lab.md`); the base plan owns the per-task tests, signatures and implementation notes, this plan owns who does what, in which files, in what order, and when live Docker may be touched.

**Goal:** Build the 22-service Day 28 platform (base plan Tasks 1–11) with three agents working concurrently without file conflicts, without fighting over the one Docker host, and without interface drift.

**Architecture:** One serial foundation task (P0) fixes every cross-lane contract: shared auth/metrics, a split Compose file set (one file per plane), one verifier module per checkpoint, a file-ownership map with an enforcing script, and a host-wide stack lock. After P0, three lanes own disjoint file sets and merge into `main` through a lock-guarded integration checkout. Unit tests run anywhere in parallel; anything that touches Docker runs only in the main checkout while holding the lock.

**Tech Stack:** As the base plan (Docker Compose multi `-f`, Python 3.13 host, FastAPI, Delta/DuckDB, Qdrant, LiteLLM, LangGraph, Prometheus/Grafana/Langfuse, pytest) plus `git worktree`.

**Spec:** `docs/superpowers/specs/2026-12-15-day28-portfolio-design.md`; base plan `docs/superpowers/plans/2026-12-15-day28-portfolio-lab.md` (its Global Constraints apply verbatim to every task here).

## Global Constraints

All base-plan Global Constraints apply. Additions and pins made by this plan:

- **Lanes:** `lane-a` "Platform & Lakehouse" (branch `lane/a-platform`), `lane-b` "Agent plane" (`lane/b-agents`), `lane-c` "Data, Observability & Release" (`lane/c-obs`). Worktrees: `git worktree add ..\vin-day28-lane-x -b lane/x-... main`. The original checkout is the **integration checkout**: nobody edits there except while holding the stack lock.
- **Compose file set** (all paths relative to `compose.yaml`, project name `vin-day28`): `compose.yaml` (name, networks `core-net agents-net obs-net sandbox-net models`, volumes, and root services `postgres minio minio-init qdrant embed-server vllm-embedding local-llm litellm`), `compose/data.yaml` (`kafka connect seed-data register-cdc pipeline airflow-init airflow airflow-scheduler`), `compose/agents.yaml` (`mcp-data mcp-knowledge mcp-actions research-agent sandbox-image sandbox-runner agent-api`), `compose/obs.yaml` (`clickhouse redis langfuse-web langfuse-worker prometheus grafana`). Always invoked as `docker compose -p vin-day28 -f compose.yaml -f compose/data.yaml -f compose/agents.yaml -f compose/obs.yaml ...` (list produced by `scripts.cli.compose_files`; files that exist only).
- **`depends_on` rule:** a service in `compose/*.yaml` may depend only on services of its own file or of root `compose.yaml`. Cross-plane readiness (e.g. mcp-knowledge → pipeline) is a runtime retry, never `depends_on`.
- **Container ports:** every Python service listens on `8000` inside its container (host ports per base plan), except `embed-server` 8080, `sandbox-runner` 8090, `litellm` 4000.
- **Seeded documents volume:** named volume `seed-docs`, written by `seed-data` at `/data/docs`, mounted read-only at `/data/docs` in `pipeline` (env `DOCS_DIR=/data/docs`).
- **Stack lock:** `~/.vin-day28-stack.lock` (host-wide, so it is shared by all worktrees). Holding it = owning the main checkout AND the Docker stack. Hold it only for merge + live verification; stale after 2 h.
- **Merge rule:** a lane merges only after `python -m pytest tests/unit -q` is green in its worktree and `python scripts/check_ownership.py <lane>` exits 0; merge is `git merge --ff-only lane/<x>` (after `git rebase main`) in the integration checkout under the lock. Live-verification failures are fixed forward in the integration checkout (lane-owned files only), then the lane rebases.
- **Env for agents:** `VIN_LANE=lane-a|lane-b|lane-c`. With it set, every Docker-touching `cli.py` command refuses unless that lane holds the lock; unset = single human operator, no check.
- **Memory:** only one full stack at a time on the 15.7 GiB host; never run `cli.py up` from a worktree.

## Review Focus

1. **Two agents run Docker at once** (port clash on 28101–28116, OOM, `down -v` wiping the other's state) → exclusive lock, refusal message names the holder: `test_stack_lock_is_exclusive`, `test_docker_commands_require_lock_holder` (P0).
2. **A lane edits another lane's file** (silent merge conflict or semantic clobber, e.g. `compose.yaml`, `scripts/cli.py`) → `test_ownership_rejects_foreign_files` + the merge-rule script (P0).
3. **A plane's Compose file can't start alone because of a cross-plane `depends_on`** (blocks partial live checks, e.g. sandbox-runner before the pipeline exists) → `test_compose_depends_on_stays_in_plane` (P0).
4. **Producer/consumer shape drift between lanes** (pipeline `/facts` keys vs `mcp-data` output vs `serving.account_features`) → single `ACCOUNT_FACT_KEYS`, asserted by `test_account_fact_keys_match_schema` (A3) and `test_mcp_data_passes_fact_keys` (B2).
5. **CRLF re-introduced by a worktree checkout or merge** (entrypoints/SQL break in Linux containers) → `test_repo_files_use_lf_endings` extended to every `*.sh`, `Dockerfile`, `*.sql`, `compose/*.yaml` (P0).

---

## Ownership Map (enforced by `scripts/check_ownership.py`)

| Lane | Owns (fnmatch patterns; longest match wins) |
|---|---|
| **lane-a** | `.gitattributes`, `.gitignore`, `pyproject.toml`, `Makefile`, `scripts/*`, `services/__init__.py`, `services/common/*` (except `mcp_auth.py`), `compose.yaml`, `compose/data.yaml`, `infra/__init__.py`, `infra/postgres/*`, `infra/litellm/*` (except `mcp_servers.py`), `infra/debezium/*`, `services/embed_server/*`, `services/pipeline/*`, `contracts/*`, `airflow/*`, `tests/__init__.py`, `tests/verify_checkpoints.py`, `tests/checkpoints/__init__.py`, `tests/checkpoints/common.py`, `tests/checkpoints/cp1.py`–`cp3.py`, `tests/unit/__init__.py`, `tests/unit/compose_util.py`, `tests/unit/test_{auth,cli,stack_lock,ownership,compose_files,litellm_render,pipeline_logic,docs_and_dags}.py`, `evidence/cp1*`–`cp3*`, `evidence/memory*` |
| **lane-b** | `services/mcp_data/*`, `services/mcp_knowledge/*`, `services/mcp_actions/*`, `services/research_agent/*`, `services/sandbox_image/*`, `services/sandbox_runner/*`, `services/agent_api/*`, `services/common/mcp_auth.py`, `infra/litellm/mcp_servers.py`, `compose/agents.yaml`, `tests/checkpoints/cp4.py`, `cp5.py`, `tests/unit/test_{mcp_and_filters,research_agent,sandbox_runner,agent_hitl}.py`, `evidence/cp4*`, `evidence/cp5*` |
| **lane-c** | `data_gen/*`, `infra/prometheus/*`, `infra/grafana/*`, `compose/obs.yaml`, `tests/checkpoints/cp6.py`, `tests/acceptance_runner.py`, `tests/unit/test_{datagen,observability_configs,acceptance_assertions}.py`, `README.md`, `TEAM.md`, `submission/*`, `evidence/cp6*`, `evidence/cp7*` |
| shared (any lane) | `docs/superpowers/*` |

P0 is exempt from the check (it creates every lane's skeleton file).

## Dependency Gates

| Gate | Condition (proof) | Unblocks |
|---|---|---|
| **G0** | P0 merged to `main` | all lanes' Wave 1 (lanes may write failing tests in their worktree before G0, then rebase) |
| **G1** | `cli.py verify --cp 1` → `CP1 PASS` on `main` (lane-a) | B1 live sandbox run, C2 prom/grafana live smoke |
| **G2** | C1 merged (`data_gen`, `data_gen/Dockerfile`) (lane-c) | A2 |
| **G3** | `verify --cp 3` → `CP3 PASS` on `main` (lane-a) | B2/B3/B4 live work (spike, CP4, CP5) |
| **G4** | `verify --cp 5` → `CP5 PASS` (lane-b) | C2 live CP6 (traces need a working `/chat`), A5 |
| **G5** | `verify` → CP1–CP6 PASS on `main` | C4 (acceptance gates, report) |

Wave schedule: **Wave 0** P0 (lane-a alone). **Wave 1** A1→A2→A3→A4 / B1→B2→B3→B4 (unit-level) / C1→C2→C3 (unit-level) in parallel. **Wave 2** live phases queue on the lock in gate order. **Wave 3** C4 (+A5).

---

### Task P0: Contracts, lock, ownership, Compose split, checkpoint skeleton (lane-a, serial, gate G0)

Implements base Task 1 with the deltas below. Everything else in base Task 1 (JWT rules, `REQUIRED_SECRETS`, `.env` generation, Makefile, `.gitattributes` first) stands.

**Files:**
- Create: `.gitattributes`, `pyproject.toml` (all lanes' deps, per base File Structure), `Makefile`, `scripts/{__init__,cli,stack_lock,check_ownership}.py`
- Create: `services/__init__.py`, `services/common/{__init__,auth,metrics,schemas}.py`
- Create: `compose.yaml` (name, networks, volumes `seed-docs` + data volumes, `services: {}`), `compose/{data,agents,obs}.yaml` (each `services: {}`)
- Create: `infra/litellm/mcp_servers.py` (stub owned by lane-b afterwards)
- Create: `tests/{__init__,verify_checkpoints}.py`, `tests/checkpoints/{__init__,common,cp1,cp2,cp3,cp4,cp5,cp6}.py` (cp1–cp6 stubs: `def check() -> list[str]: return ["not implemented"]`), `tests/unit/{__init__,compose_util}.py`
- Test: `tests/unit/test_{auth,cli,stack_lock,ownership,compose_files}.py`

**Interfaces:**
- Produces (beyond base Task 1; `issue_jwt/verify_jwt/check_tool_access/allowed_doc_roles/verify_bearer_token`, `REQUIRED_SECRETS`, `init_env`, `validate_llm_mode_env`, `check_docker_memory` are unchanged):
  - `REQUIRED_SECRETS` additionally contains `AIRFLOW_ADMIN_PASSWORD`.
  - `scripts.stack_lock.acquire(owner: str, path: Path | None = None, stale_after_seconds: int = 7200) -> None` (raises `RuntimeError` naming the holder; re-entrant for the same owner; writes JSON `{owner, at}`), `release(owner: str, path: Path | None = None) -> None` (raises `RuntimeError` if `owner` is not the holder), `holder(path: Path | None = None) -> str | None`, `require_holder(owner: str | None, path: Path | None = None) -> None` (no-op when `owner is None`; `RuntimeError` if lock unheld or held by someone else). Default path `Path.home() / ".vin-day28-stack.lock"`.
  - `scripts.cli`: `compose_files(root: Path) -> list[str]` (`["compose.yaml", *sorted(compose/*.yaml)]` relative names); subcommand `lock acquire|release` (owner = `$VIN_LANE`); every docker-touching subcommand (`models up switch verify test status stop`) first calls `require_holder(os.environ.get("VIN_LANE"))`; `verify [--cp N]` execs `python -m tests.verify_checkpoints …`; `test [args…]` execs `python -m tests.acceptance_runner …` (all args passed through); `up` also runs `docker compose … --profile build-only build` for every build-only service (so no lane edits `cli.py` to build its helper images).
  - `scripts.check_ownership.OWNERSHIP: dict[str, list[str]]` (the table above), `owner_of(path: str) -> str | None`, `violations(lane: str, changed: list[str]) -> list[str]` (paths not owned by `lane` and not `docs/superpowers/*`); CLI `python scripts/check_ownership.py <lane>` diffs `main...HEAD`, prints violations, exit 1 if any.
  - `services.common.schemas.ACCOUNT_FACT_KEYS: tuple[str, ...]` = `("account_id","display_name","region","segment","status","credit_vnd","confirmed_orders_count","confirmed_total_vnd","open_credit_requests_count","gold_version","updated_at")` (matches `serving.account_features`).
  - `tests.unit.compose_util.load_merged_compose(root: Path | None = None) -> dict` (root `compose.yaml` + every `compose/*.yaml`, `services` dicts merged) and `plane_of(service: str, root: Path | None = None) -> str` (`"root"|"data"|"agents"|"obs"`).
  - `infra.litellm.mcp_servers.render_mcp_servers(env: dict[str, str]) -> dict[str, dict]` → `{"mcp_data": {"url": "http://mcp-data:8000/mcp", "transport": "http"}, "mcp_knowledge": {...mcp-knowledge...}, "mcp_actions": {...mcp-actions...}}` (best-effort; lane-b's spike B2 may change field names).
  - `tests.verify_checkpoints.main(argv: list[str]) -> int` (`--cp N` or all; prints `CPn PASS` / `CPn FAIL: <msg>` per check; exit 0 only if all pass); `tests.checkpoints.common`: `load_env() -> dict[str, str]`, `host_url(service: str) -> str` (from the base-plan port table), `jwt_for(role: str, sub: str | None = None) -> str`, `compose_exec(service: str, *cmd: str) -> str`.
- Consumes: nothing.

- [ ] **Step 1: Write the failing tests** (base Task 1 tests split by module: `test_auth.py` = JWT + RBAC tests; `test_cli.py` = `init_env`, `validate_llm_mode_env`, LF test), plus the new tests:

```python
# tests/unit/test_stack_lock.py
import pytest
from scripts.stack_lock import acquire, holder, release, require_holder


def test_stack_lock_is_exclusive(tmp_path):
    p = tmp_path / "lock"
    acquire("lane-a", p)
    acquire("lane-a", p)  # re-entrant
    with pytest.raises(RuntimeError, match="lane-a"):
        acquire("lane-b", p)
    with pytest.raises(RuntimeError):
        release("lane-b", p)
    acquire("lane-b", p, stale_after_seconds=0)  # stale takeover
    assert holder(p) == "lane-b"
    release("lane-b", p)
    assert holder(p) is None


def test_docker_commands_require_lock_holder(tmp_path):
    p = tmp_path / "lock"
    require_holder(None, p)  # human/solo: no check
    with pytest.raises(RuntimeError):
        require_holder("lane-a", p)  # unheld
    acquire("lane-b", p)
    with pytest.raises(RuntimeError, match="lane-b"):
        require_holder("lane-a", p)
    require_holder("lane-b", p)
```

```python
# tests/unit/test_ownership.py
from scripts.check_ownership import OWNERSHIP, owner_of, violations


def test_ownership_rejects_foreign_files():
    assert violations("lane-b", ["services/mcp_data/app.py", "compose/agents.yaml"]) == []
    assert violations("lane-b", ["compose.yaml", "scripts/cli.py"]) == ["compose.yaml", "scripts/cli.py"]
    assert violations("lane-c", ["data_gen/generate.py", "docs/superpowers/plans/x.md"]) == []
    assert owner_of("infra/litellm/mcp_servers.py") == "lane-b"
    assert owner_of("infra/litellm/render_config.py") == "lane-a"
    assert owner_of("tests/checkpoints/cp4.py") == "lane-b"
    assert owner_of("tests/checkpoints/cp6.py") == "lane-c"
    assert set(OWNERSHIP) == {"lane-a", "lane-b", "lane-c"}
```

```python
# tests/unit/test_compose_files.py
from pathlib import Path
from tests.unit.compose_util import load_merged_compose, plane_of

ROOT = Path(__file__).resolve().parents[2]


def test_compose_depends_on_stays_in_plane():
    merged = load_merged_compose(ROOT)
    for name, svc in merged["services"].items():
        deps = svc.get("depends_on", {})
        for dep in (deps if isinstance(deps, (list, dict)) else []):
            assert plane_of(dep, ROOT) in {plane_of(name, ROOT), "root"}, f"{name} -> {dep}"


def test_compose_binds_localhost_and_limits_memory():  # moved here from base Task 2
    merged = load_merged_compose(ROOT)
    assert merged["name"] == "vin-day28"
    for name, svc in merged["services"].items():
        assert all(str(p).startswith("127.0.0.1:") for p in svc.get("ports", [])), name
        if svc.get("restart") != "no" and "build-only" not in svc.get("profiles", []):
            assert "mem_limit" in svc, name
```

Extend `test_repo_files_use_lf_endings` to assert no `\r\n` in `.gitattributes`, `Makefile`, `scripts/*.py`, and every tracked `*.sh`, `Dockerfile`, `*.sql`, `compose.yaml`, `compose/*.yaml`.

- [ ] **Step 2: Run to verify failure** — `python -m pytest tests/unit -q` → `ModuleNotFoundError: No module named 'scripts'`.
- [ ] **Step 3: Implement** all Files above per Interfaces; `.gitattributes` first, then `git add --renormalize .`; `stack_lock` writes atomically with `os.open(..., O_CREAT|O_EXCL)` and falls back to stale-takeover; `owner_of` picks the longest matching `fnmatch` pattern; `check_ownership.py` shells `git diff --name-only main...HEAD`. `.env.example` updated with `AIRFLOW_ADMIN_PASSWORD`, `LOCAL_LLM_MODEL`, `LLM_MODE`, `LANGFUSE_HOST`.
- [ ] **Step 4: Run to verify pass** — `python -m pytest tests/unit -q` → all pass; `python scripts/cli.py verify --cp 1` prints `CP1 FAIL: not implemented` (stub, expected).
- [ ] **Step 5: Create the worktrees and tag the gate**

```bash
git add -A && git commit -m "feat(p0): contracts, stack lock, ownership map, compose split, checkpoint skeleton"
git worktree add ../vin-day28-lane-a -b lane/a-platform main
git worktree add ../vin-day28-lane-b -b lane/b-agents main
git worktree add ../vin-day28-lane-c -b lane/c-obs main
```

Gate **G0** passed when this commit is on `main`.

---

## Lane A — Platform & Lakehouse (`VIN_LANE=lane-a`)

### Task A1: CP1 core infra (= base Task 2)

**Files:** as base Task 2, with: services in root `compose.yaml` only; `tests/checkpoints/cp1.py` (not `verify_checkpoints.py`); `infra/litellm/render_config.py` imports `render_mcp_servers`; the third base test (`test_compose_binds_localhost_and_limits_memory`) already lives in P0.
**Interfaces:**
- Produces (delta): `render_litellm_config(mode: str, env: dict[str, str], llm_env: dict[str, str], with_langfuse: bool = False) -> str` — adds top-level `mcp_servers` from `render_mcp_servers(env)`; when `with_langfuse`, adds `litellm_settings: {success_callback: ["langfuse"], failure_callback: ["langfuse"]}`. `cli.py up` passes `with_langfuse="langfuse-web" in load services of compose_files(root)`.
- Consumes: P0 outputs.
- [ ] Steps 1–6 of base Task 2 (host `.wslconfig` step included; evidence in `evidence/cp1-core.txt`). Add one test: `test_render_litellm_langfuse_and_mcp_blocks` asserting `mcp_servers` has the 3 keys always and `success_callback` appears only with `with_langfuse=True`.
- [ ] Merge under the lock; run `verify --cp 1` from the integration checkout → **G1**.

### Task A2: CP2 Kafka + Debezium (= base Task 3, part b)

**Prerequisite:** **G2** (C1 merged). **Files:** `infra/debezium/{connector.json.tmpl,register.sh}`, `compose/data.yaml` (`kafka`, `connect`, `seed-data`, `register-cdc`), `tests/checkpoints/cp2.py`.
**Interfaces:**
- Consumes: `data_gen.seed_postgres.seed(dsn, seed)`, `data_gen/Dockerfile` (image for `seed-data`, command `python -m data_gen.seed_postgres`, env `SEED_DSN`, `SEED`), `data_gen.generate.write_dataset_files(seed, out_dir)` (docs land in volume `seed-docs` at `/data/docs`).
- Produces: topics `vin.crm.accounts|vin.erp.orders|vin.erp.credit_requests`, 1 partition each.
- [ ] Base Task 3 Step 3 (compose/Debezium bullets) and Step 4 `check_cp2()` only (the `test_datagen` test belongs to C1). Run `verify --cp 2` under the lock → `CP2 PASS`; evidence `evidence/cp2-cdc.txt`; commit `feat(cp2): kafka KRaft, debezium CDC, seed job`.

### Task A3: Lakehouse engine + pipeline API (= base Task 4)

**Files:** as base Task 4, service in `compose/data.yaml`.
**Interfaces:** as base Task 4; additionally `get_account_fact` and `GET /facts/{id}` return exactly `ACCOUNT_FACT_KEYS`.
- [ ] Base Task 4 Steps 1–5, plus in `tests/unit/test_pipeline_logic.py`:

```python
from services.common.schemas import ACCOUNT_FACT_KEYS

def test_account_fact_keys_match_schema(tmp_path):
    # reuse the first base test's events/engine setup (helper fixture `published_engine`)
    assert tuple(published_engine.get_account_fact("C-1001")) == ACCOUNT_FACT_KEYS
```

### Task A4: Documents → Qdrant + Airflow + CP3 (= base Task 5)

**Files:** as base Task 5, services in `compose/data.yaml`; `check_cp3()` in `tests/checkpoints/cp3.py`; pipeline reads docs from `DOCS_DIR=/data/docs`.
- [ ] Base Task 5 Steps 1–5. `verify --cp 3` under the lock → `CP3 PASS` → **G3** (announce in the shared log below).

### Task A5: Memory and restart evidence (after G4)

**Files:** Create `evidence/memory-cloud.txt`, `evidence/memory-local.txt`.
- [ ] With the lock held and the full stack up in `cloud` then `local` mode, run `docker stats --no-stream` after 5 minutes idle and after one acceptance pass; save raw output. Confirm each container under its `mem_limit` and total RSS inside design §5.4 ranges; if a service exceeds its limit, fix its `mem_limit` in the owning plane file (cross-lane fix: ask the owner via the shared log, do not edit).
- [ ] Commit `docs(evidence): docker stats memory benchmark cloud vs local`.

---

## Lane B — Agent plane (`VIN_LANE=lane-b`)

All B tasks write only `compose/agents.yaml` for Compose changes. No `cli.py`, no `render_config.py` edits.

### Task B1: Hardened sandbox-runner (= base Task 8, first because it has no cross-lane dependencies)

**Files:** as base Task 8 minus `cli.py`; `sandbox-image` (`profiles: ["build-only"]`) and `sandbox-runner` in `compose/agents.yaml`.
- [ ] Base Task 8 Steps 1–3 (unit) in the worktree; Step 4 live part under the lock **after G1**, bringing up only `sandbox-image` + `sandbox-runner` (`python scripts/cli.py up` builds build-only images by P0 contract). Evidence `evidence/cp5-sandbox.txt`.
- [ ] Commit `feat(cp5): hardened ephemeral sandbox-runner`.

### Task B2: Three MCP servers + LiteLLM MCP routing (= base Task 6)

**Files:** as base Task 6, plus `infra/litellm/mcp_servers.py` (replace P0 stub), compose in `compose/agents.yaml`; **no** `render_config.py`/`compose.yaml` edits.
**Interfaces:**
- Produces (delta): `render_mcp_servers(env)` final shape that LiteLLM v1.111 accepts (decided by the spike); `MCP_ROUTE` default recorded in `evidence/cp4-mcp-spike.txt` and in `compose/agents.yaml` `agent-api` env.
- Consumes: `ACCOUNT_FACT_KEYS`; pipeline `/facts` etc. over HTTP at runtime only.
- [ ] Wave 1 (no stack needed): base Task 6 Steps 2–4 (tests + implementation), plus

```python
from services.common.schemas import ACCOUNT_FACT_KEYS
from services.mcp_data.app import shape_account_fact

def test_mcp_data_passes_fact_keys():
    fact = dict.fromkeys(ACCOUNT_FACT_KEYS, 1)
    assert tuple(shape_account_fact(fact)) == ACCOUNT_FACT_KEYS and "gold_version" in shape_account_fact(fact)
```
- [ ] Wave 2 (after **G3**, under the lock): base Task 6 Step 1 spike, then Step 5. Change only `mcp_servers.py` if the spike needs different LiteLLM fields.

### Task B3: A2A research-agent (= base Task 7)

**Files:** as base Task 7; `check_cp4()` in `tests/checkpoints/cp4.py`; compose in `compose/agents.yaml`.
- [ ] Wave 1: base Task 7 Steps 1–3 (unit + implement). Wave 2 (after G3): Steps 4–5 → `verify --cp 4` → `CP4 PASS`; commit `feat(cp4): A2A research-agent and CP4 verification`.

### Task B4: agent-api (= base Task 9)

**Files:** as base Task 9; `check_cp5()` in `tests/checkpoints/cp5.py`; compose in `compose/agents.yaml`.
- [ ] Wave 1: base Task 9 Steps 1–3; code for both `MCP_ROUTE` values behind the env switch. Wave 2 (after G3 and CP4): Step 4 → `verify --cp 5` → `CP5 PASS` = **G4**; evidence `evidence/cp5-agent.txt`.

---

## Lane C — Data, Observability & Release (`VIN_LANE=lane-c`)

### Task C1: Deterministic dataset (= base Task 3, part a — highest priority, unblocks A2)

**Files:** `data_gen/{__init__,generate,seed_postgres}.py`, `data_gen/Dockerfile`, `tests/unit/test_datagen.py`.
**Interfaces:** as base Task 3 plus: `python -m data_gen.seed_postgres` reads `SEED` (default 28) and `SEED_DSN`, seeds Postgres (no-op if `crm.accounts` populated), then writes docs via `write_dataset_files(seed, Path("/data"))`; `data_gen/Dockerfile` builds with `context: .` and copies only `data_gen/` (the package is standalone, so it is the one exception to the base plan's `services/common` copy rule).
- [ ] Base Task 3 Steps 1–2, 3 (generator bullet only), 4 (`pytest` only), 5. Merge immediately → **G2**.

### Task C2: Prometheus, Grafana, Langfuse (= base Task 10)

**Files:** as base Task 10 but compose in `compose/obs.yaml` only, and LiteLLM's Langfuse callback comes from `render_config(with_langfuse=True)` (lane-a) — in `obs.yaml` add to `litellm` only `environment: {LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY}` (Compose merges it). `check_cp6()` in `tests/checkpoints/cp6.py`.
- [ ] Wave 1: base Task 10 Steps 1–3 (unit tests + configs). Wave 2: Steps 4–5 live — Prometheus/Grafana/Langfuse bring-up smoke after **G1**; full `verify --cp 6` after **G4** → `CP6 PASS`.

### Task C3: Acceptance runner logic (= base Task 11, Steps 1–4)

**Files:** `tests/acceptance_runner.py`, `tests/unit/test_acceptance_assertions.py`.
- [ ] Base Task 11 Steps 1–4 in Wave 1 (pure-logic helpers and case definitions; cases run live only in C4). `cli.py test …` already passes args through (P0).

### Task C4: Release gates, evidence, portfolio docs (= base Task 11, Steps 5–8; after **G5**)

**Files:** `evidence/cp7-*`, `README.md`, `TEAM.md`, `submission/REPORT.md`.
- [ ] Before G5 (idle time): draft `README.md` (≤ 10 commands incl. worktree-free path for a solo reader, `.wslconfig`, port table, `switch`), `TEAM.md`, and `submission/REPORT.md` sections not needing evidence.
- [ ] After G5, under the lock: base Task 11 Steps 5–8 (cloud ×3 from clean volumes, local gate, secret scan, finish REPORT with `evidence/memory-*.txt` from A5 and the MCP spike outcome from B2). Commit `feat(cp7): acceptance runner, cloud/local evidence, portfolio report`.

---

## Coordination Log

Append-only file `docs/superpowers/plans/coordination.md` (shared path, any lane may append). One line per event: `<UTC time> <lane> <gate|request|blocked>: <text>`. Cross-lane change requests ("lane-a: need `X` in `compose.yaml`") go here, never as a direct edit.

## Self-Review

- **Spec coverage:** every base Task 1–11 appears exactly once (T1→P0, T2→A1, T3→C1+A2, T4→A3, T5→A4, T6→B2, T7→B3, T8→B1, T9→B4, T10→C2, T11→C3+C4); no spec requirement is added or dropped. New work is orchestration only (lock, ownership, compose split, checkpoint modules, A5 evidence).
- **Deltas to the base plan recorded here:** Compose split + `depends_on` rule; `render_config` gains `with_langfuse` and `mcp_servers`; `mcp_servers.py` owned by lane-b; `cli.py` has generic build-only/verify/test pass-through; seeded docs volume pinned; `verify_checkpoints.py` → `tests/checkpoints/cpN.py`; base Task 2's compose test and Task 1's test file moved/split.
- **Type consistency:** `ACCOUNT_FACT_KEYS`, `compose_files`, `render_mcp_servers`, `render_litellm_config(..., with_langfuse)`, `check() -> list[str]` per checkpoint are named identically wherever used.
- **Proportion:** this plan carries only decisions the base plan lacks; code appears only for new tests.

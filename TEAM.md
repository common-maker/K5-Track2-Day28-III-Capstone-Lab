# TEAM

Nhóm gồm **2 thành viên** thực hiện song song theo 3 nhánh kỹ thuật (`lane/a-platform`, `lane/b-agents`, `lane/c-obs`) và tích hợp về `main`.

| Vai trò | Họ tên | MSSV | GitHub | Phạm vi |
|---|---|---|---|---|
| TV1 | Mai Xuân Khang | 2A202603722 | [KhangMai123](https://github.com/KhangMai123) | Nền tảng, dữ liệu, tích hợp, sửa lỗi liên dịch vụ và nghiệm thu |
| TV2 · Chủ repo | Nguyễn Văn Hậu | 2A202603932 | [common-maker](https://github.com/common-maker) | Agent, MCP, sandbox, dữ liệu mẫu, quan sát, bộ nghiệm thu và khung tài liệu |

## Phân công công việc theo Task ID

### TV1 (`lane/a-platform`)

- `P0`: Khung hợp đồng chung (`services/common/auth.py`, `metrics.py`, `schemas.py`), khóa stack (`scripts/stack_lock.py`), kiểm tra quyền file (`scripts/check_ownership.py`), tách Compose (`compose.yaml`, `compose/{data,agents,obs}.yaml`), khung checkpoint (`tests/verify_checkpoints.py`, `tests/checkpoints/*`), `scripts/cli.py`, `Makefile`, `.gitattributes`.
- `A1`: Hạ tầng lõi `CP1` (`postgres`, `minio`, `qdrant`, `embed-server`, `litellm`, `infra/litellm/render_config.py`, `tests/checkpoints/cp1.py`) và kiểm chứng live `CP1`.
- `A2`: Kafka KRaft, Debezium Connect, `seed-data`, `register-cdc` (`compose/data.yaml`, `infra/debezium/*`, `tests/checkpoints/cp2.py`) và kiểm chứng live `CP2`.
- `A3`: Engine Lakehouse và `pipeline` API (`services/pipeline/*`, `contracts/*`, `docs/GOLD.md`).
- `A4`: Airflow DAGs (`airflow/*`), luồng tài liệu vào Qdrant, `tests/checkpoints/cp3.py` và kiểm chứng live `CP3`.
- `A5`: Đo đạc RAM thực tế (`docker stats`) ở chế độ local (`evidence/memory-local.txt`) cùng các lượt chạy kiểm chứng live trên Docker.


- Tích hợp hai nhánh B/C, kiểm tra ba lượt, bổ sung bản sửa, ảnh và số đo trong báo cáo.

### TV2 (`lane/b-agents` và `lane/c-obs`)

- `C1`: Bộ sinh dữ liệu tiếng Việt xác định và script nạp Postgres (`data_gen/*`, `tests/unit/test_datagen.py`).
- `B1`: Dịch vụ thực thi mã cô lập `sandbox-runner` và `sandbox-image` (`services/sandbox_image/*`, `services/sandbox_runner/*`, `tests/unit/test_sandbox_runner.py`).
- `B2`: 3 MCP server (`mcp-data`, `mcp-knowledge`, `mcp-actions`), `services/common/mcp_auth.py`, `infra/litellm/mcp_servers.py`, `tests/unit/test_mcp_and_filters.py`.
- `B3`: A2A `research-agent`, `tests/checkpoints/cp4.py`, `tests/unit/test_research_agent.py`.
- `B4`: `agent-api` (LangChain `create_agent`, LangGraph `PostgresSaver`, HITL `interrupt`, RBAC, tracing), `tests/checkpoints/cp5.py`, `tests/unit/test_agent_hitl.py`.
- `C2`: Cấu hình quan sát Prometheus, Grafana (>= 12 panel), Langfuse (`compose/obs.yaml`, `infra/prometheus/*`, `infra/grafana/*`, `tests/checkpoints/cp6.py`, `tests/unit/test_observability_configs.py`).
- `C3`: Bộ chạy kiểm thử chấp nhận 10 ca và unit test assertion (`tests/acceptance_runner.py`, `tests/unit/test_acceptance_assertions.py`).
- `C4`: Tài liệu nộp bài và đối chiếu bằng chứng (`README.md`, `TEAM.md`, `submission/REPORT.md`, rà soát `evidence/cp7-*`).

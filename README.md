# Trợ lý dữ liệu nội bộ — Day 28 Capstone Lab (`vin-day28`)

Nền tảng trợ lý dữ liệu nội bộ tiếng Việt chạy hoàn toàn cục bộ bằng Docker Compose trên Windows/Linux: thu thập thay đổi từ Postgres (CRM/ERP) qua Debezium/Kafka vào Lakehouse Delta trên MinIO (Bronze -> Silver -> ODCS Contract -> Gold -> Publish), lập chỉ mục tài liệu chính sách vào Qdrant (384 chiều, offline), phục vụ hội thoại qua `agent-api` (LangChain + LangGraph PostgresSaver + duyệt người HITL), 3 MCP server phân quyền 2 lớp, A2A `research-agent`, `sandbox-runner` cô lập, và quan sát qua Prometheus, Grafana, Langfuse.

## Kiến trúc 4 mặt phẳng

| Mặt phẳng | File Compose | Thành phần chính | Trách nhiệm |
|---|---|---|---|
| **Hạ tầng (Root)** | `compose.yaml` | `postgres` (pgvector), `minio`, `qdrant`, `embed-server` (hoặc `vllm-embedding` qua profile `vllm`), `local-llm` (profile `local-llm`), `litellm` | Lưu trữ lõi, mạng (`core-net`, `agents-net`, `obs-net`, `sandbox-net`, `models`), cổng gateway `llm`/`embed` |
| **Dữ liệu** | `compose/data.yaml` | `kafka` (KRaft), `connect` (Debezium), `seed-data`, `register-cdc`, `pipeline`, `airflow`, `airflow-scheduler` | Sinh dữ liệu xác định, CDC, ETL Delta (Bronze/Silver/Gold), ODCS contract, OpenLineage, nạp Qdrant |
| **Agent** | `compose/agents.yaml` | `agent-api`, `mcp-data`, `mcp-knowledge`, `mcp-actions`, `research-agent`, `sandbox-runner`, `sandbox-image` | Hội thoại, bộ nhớ Postgres, duyệt người HITL, RBAC 2 lớp (JWT HS256), A2A JSON-RPC, sandbox Python |
| **Quan sát** | `compose/obs.yaml` | `prometheus`, `grafana`, `langfuse-web`, `langfuse-worker`, `clickhouse`, `redis` | Metrics (`day28_*`), 5 SLO/alert rules, dashboard >= 12 panel, trace Langfuse nối `traceparent` |

## Yêu cầu máy (Windows)

- **RAM:** 16 GiB trở lên (WSL2 cấp `12GB` RAM, `8GB` swap).
- **Phần mềm:** Docker Desktop (WSL2 backend, `docker compose` v2), Git, Python 3.13.
- **Lưu ý:** Không cần GPU. Mặc định dùng `embed-server` nhẹ (`fastembed` ONNX CPU, 384 chiều, offline `./models`) thay cho `vllm-embedding` (~3.5 GiB RAM); `vllm-embedding` vẫn được giữ trong profile `vllm`.

## Khởi chạy từ máy Windows sạch (<= 10 lệnh)

Thực hiện tuần tự các lệnh PowerShell sau (sau bước 1, khởi động lại Docker Desktop để nhận cấu hình WSL2 mới):

1. Cấu hình bộ nhớ WSL2 (`%USERPROFILE%\.wslconfig`) và khởi động lại WSL:
```powershell
Set-Content -Path "$env:USERPROFILE\.wslconfig" -Value "[wsl2]`nmemory=12GB`nswap=8GB`nprocessors=8"; wsl --shutdown
```

2. Clone repository và vào thư mục dự án:
```powershell
git clone <URL_REPO> vin-day28; Set-Location vin-day28
```

3. Tạo môi trường ảo Python và cài đặt phụ thuộc phát triển:
```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -e .[dev]
```

4. Khởi tạo file `.env` với các bí mật ngẫu nhiên (>= 24 ký tự):
```powershell
python scripts/cli.py init-env
```

5. Tạo `.llm.env` chứa khóa API nhà cung cấp mô hình (thay `sk-...` bằng khóa thật của bạn; bỏ qua nếu chỉ dùng chế độ `local`):
```powershell
Set-Content -Path .llm.env -Value "LLM_API_KEY=sk-...`nLLM_MODEL=openrouter/anthropic/claude-3.5-haiku"
```

6. Tải sẵn mô hình embedding offline vào `./models` (thêm `--with-local-llm` nếu dùng chế độ `local`):
```powershell
python scripts/cli.py models
```

7. Dựng toàn bộ stack `vin-day28` và chờ các dịch vụ sẵn sàng:
```powershell
python scripts/cli.py up
```

8. Kiểm tra toàn bộ 6 checkpoint (`CP1`–`CP6`):
```powershell
python scripts/cli.py verify
```

9. Chạy bộ kiểm thử chấp nhận 10 ca (`CP7`):
```powershell
python scripts/cli.py test
```

10. Xem trạng thái dịch vụ và dừng stack khi hoàn tất:
```powershell
python scripts/cli.py status; python scripts/cli.py stop
```

> **Ghi chú:** Trên Linux/macOS hoặc Git Bash có `make`, các mục tiêu `make models`, `make up`, `make verify`, `make test`, `make status`, `make stop`, `make switch MODE=local` gọi trực tiếp `scripts/cli.py`. Khi làm việc song song nhiều nhánh với biến môi trường `VIN_LANE`, dùng thêm `python scripts/cli.py lock acquire` / `lock release`.

## Bảng cổng dịch vụ (`127.0.0.1` only)

Mọi cổng chỉ bind về `127.0.0.1`, không mở ra mạng ngoài:

| Dịch vụ | Cổng host | Giao thức / Ghi chú |
|---|---|---|
| `agent-api` | `127.0.0.1:28101` | FastAPI (`/chat`, `/chat/resume`, `/auth/login`, `/tools/call`, `/metrics`) |
| `airflow` | `127.0.0.1:28102` | Airflow Web UI (`dag_lakehouse` 1 phút, `dag_documents` 10 phút) |
| `minio` | `127.0.0.1:28103` / `28104` | S3 API (`28103`) và MinIO Console (`28104`) |
| `grafana` | `127.0.0.1:28105` | Dashboard quan sát (>= 12 panel) |
| `prometheus` | `127.0.0.1:28106` | Thu thập metrics & đánh giá SLO/alert |
| `qdrant` | `127.0.0.1:28107` | Vector DB (bật `api-key`, lọc `min_role` trong truy vấn) |
| `litellm` | `127.0.0.1:28108` | Gateway LLM (`llm`, `embed`, `/mcp`, `/metrics/`) |
| `langfuse-web` | `127.0.0.1:28109` | Giao diện trace LLM & tool spans |
| `research-agent` | `127.0.0.1:28111` | A2A JSON-RPC (`/.well-known/agent-card.json`, `POST /`) |
| `mcp-data` | `127.0.0.1:28112` | MCP Streamable HTTP (`describe_dataset`, `read_crm`, `read_erp`, `query_gold`, `get_lineage`) |
| `mcp-knowledge` | `127.0.0.1:28113` | MCP Streamable HTTP (`search_documents`, `get_document`) |
| `mcp-actions` | `127.0.0.1:28114` | MCP Streamable HTTP (`create_credit_request`) |
| `connect` | `127.0.0.1:28115` | Debezium Kafka Connect REST API |
| `pipeline` | `127.0.0.1:28116` | FastAPI Lakehouse (`/steps/*`, `/facts/*`, `/gold/*`, `/lineage/*`, `/tables`) |

## Chuyển đổi chế độ LLM (`cloud` vs `local`)

LiteLLM luôn phục vụ một alias duy nhất `llm` cho `agent-api` và `research-agent`. Chuyển đổi chế độ qua CLI:

```powershell
python scripts/cli.py switch local
python scripts/cli.py switch cloud
```

Hoặc qua `Makefile`:

```bash
make switch MODE=local
make switch MODE=cloud
```

Kỳ vọng theo từng chế độ:
- **Chế độ `cloud`:** Dùng API key trong `.llm.env`. Mục tiêu đạt `10/10` ca chấp nhận ở `python scripts/cli.py test` trong 3 lần chạy liên tiếp từ volume sạch.
- **Chế độ `local`:** Bật container `ollama` (profile `local-llm`, mặc định `qwen2.5:3b` cho máy 16 GiB RAM). Mục tiêu đạt `CP1`–`CP6` PASS và vượt qua các ca an toàn `4` (chống ghi trùng HITL), `7` (viewer bị từ chối ERP/ghi), `10` (chống prompt injection); kết quả các ca còn lại và độ trễ được ghi vào `submission/REPORT.md` để đối chiếu.

## Kiểm thử

- **Unit test (offline, không cần Docker):**
```powershell
python -m pytest tests/unit -q
```
- **Kiểm tra từng checkpoint (khi stack đang chạy):**
```powershell
python scripts/cli.py verify --cp 1
```
- **Chạy bộ chấp nhận (khi stack đang chạy):**
```powershell
python scripts/cli.py test
```

## Tài liệu và bằng chứng

- [evidence/](evidence/): lưu log và kết quả kiểm chứng thực tế của `CP1`–`CP7` và số đo RAM (`memory-cloud.txt`, `memory-local.txt`).
- [submission/REPORT.md](submission/REPORT.md): báo cáo tổng hợp theo mẫu [REPORT_TEMPLATE.md](REPORT_TEMPLATE.md).
- Tài liệu đặc tả: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md), [docs/DATA-SPEC.md](docs/DATA-SPEC.md), [docs/API-SPEC.md](docs/API-SPEC.md), [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Giới hạn đã biết

- **Sandbox runtime trên Windows:** gVisor (`runsc`) chỉ hỗ trợ Linux; trên Windows Docker Desktop, `sandbox-runner` tự dò `runsc` và fallback sang `runc` kèm các cờ cứng hóa (`network_disabled=True`, `read_only=True`, `cap_drop=["ALL"]`, `no-new-privileges:true`, `user="65534:65534"`, `tmpfs` `noexec`, giới hạn `pids_limit=64`, `mem_limit=256m`, `nano_cpus=500_000_000`, timeout 10 giây, xóa container ngay trong `finally`).
- **Mount `docker.sock`:** `sandbox-runner` mount `/var/run/docker.sock` để tạo container tạm; người gọi chỉ truyền được `code` (không chọn được image, mount hay mạng), nhưng đây vẫn là rủi ro đã biết và chỉ phù hợp môi trường lab đơn người dùng.

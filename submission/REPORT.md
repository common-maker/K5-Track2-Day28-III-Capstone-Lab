# Báo cáo nhóm — Day 28 Capstone Lab (`vin-day28`)

## 1. Tổng quan

Hệ thống **Trợ lý dữ liệu nội bộ Day 28** (`vin-day28`) được thiết kế theo kiến trúc **4 mặt phẳng** gồm 22 dịch vụ logic trên Docker Compose:

- **Hạ tầng gốc (`compose.yaml`):** `postgres` (`pgvector/pgvector:pg16`, `wal_level=logical`), `minio` (+ `minio-init`), `qdrant`, `embed-server` (hoặc `vllm-embedding` qua profile `vllm`), `local-llm` (`ollama/ollama` qua profile `local-llm`), `litellm`, cùng 5 mạng nội bộ (`core-net`, `agents-net`, `obs-net`, `sandbox-net`, `models`).
- **Mặt phẳng Dữ liệu (`compose/data.yaml`):** `kafka` (KRaft), `connect` (Debezium), `seed-data`, `register-cdc`, `pipeline` (FastAPI + DuckDB + `deltalake` + `pyarrow` + OpenLineage), `airflow` và `airflow-scheduler`.
- **Mặt phẳng Agent (`compose/agents.yaml`):** `agent-api` (FastAPI + LangChain `create_agent` + LangGraph `PostgresSaver`), `mcp-data`, `mcp-knowledge`, `mcp-actions`, `research-agent` (A2A JSON-RPC), `sandbox-runner` và `sandbox-image`.
- **Mặt phẳng Quan sát (`compose/obs.yaml`):** `prometheus`, `grafana`, `langfuse-web`, `langfuse-worker`, `clickhouse`, `redis`.

### Khác biệt thiết kế so với đặc tả gốc và lý do

1. **Tách Compose theo mặt phẳng và khóa điều phối (`scripts/stack_lock.py`):** Tách `compose.yaml` (root) và `compose/{data,agents,obs}.yaml` để các nhánh làm việc song song mà không xung đột file, đồng thời vẫn gọi thống nhất qua `docker compose -p vin-day28 -f ...`. Các dịch vụ trong `compose/*.yaml` chỉ khai báo `depends_on` nội bộ hoặc tới dịch vụ root; phụ thuộc chéo mặt phẳng dùng retry lúc chạy.
2. **Chuyển đổi 2 chế độ LLM (`LLM_MODE=cloud|local`):** LiteLLM (`127.0.0.1:28108`) luôn phục vụ một alias `llm` duy nhất. Chế độ `cloud` đọc khóa từ `.llm.env`; chế độ `local` bật profile `local-llm` (`ollama`, mặc định `qwen2.5:3b`) qua một lệnh `python scripts/cli.py switch cloud|local` để vừa đảm bảo độ chính xác với `cloud`, vừa cho phép chạy offline 0 chi phí API với `local`.
3. **Thay `vllm-embedding` mặc định bằng `embed-server` nhẹ:** Máy chủ chạy thực nghiệm có **15.7 GiB RAM vật lý** (không GPU), trong khi `vllm/vllm-openai-cpu` tiêu thụ khoảng **~3.5 GiB RAM**. Dựa trên quy định tại `docs/SERVICES.md` cho phép thay máy chủ embedding chuẩn OpenAI `/v1/embeddings` miễn giữ alias `embed` và 384 chiều, hệ thống mặc định dùng `embed-server` (`fastembed` / ONNX Runtime CPU với `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, `mem_limit: 640m`, mount `./models/embed` chỉ đọc trên mạng nội bộ `models` không Internet). Profile `--profile vllm` vẫn giữ cấu hình `vllm-embedding` cho máy Linux nhiều RAM.
4. **Định nghĩa `confirmed_total_vnd`:** Thống nhất tính `SUM(amount_vnd)` trên `erp.orders` với `status IN ('confirmed', 'paid')` tại cả `pipeline` (`gold/account_facts`, `serving.account_features`), `mcp-data` và system prompt của `agent-api`.
5. **Định tuyến MCP (`MCP_ROUTE=litellm|direct`):** `agent-api` hỗ trợ cả hai đường gọi MCP qua biến môi trường `MCP_ROUTE` (mặc định chốt theo kết quả spike chuyển tiếp JWT qua LiteLLM `/mcp`).

> **THIẾU BẰNG CHỨNG:** Kết quả spike chuyển tiếp JWT qua LiteLLM `/mcp` (`MCP_ROUTE=litellm` hay `direct`) — nguồn: TV1 chạy spike Task B2 (`evidence/cp4-mcp-spike.txt`)

## 2. Môi trường chạy thật

- **Quyết định runtime sandbox:** `sandbox-runner` tự động dò `runsc` (gVisor) trong `docker info` (`pick_runtime`). Trên Windows Docker Desktop không có gVisor, hệ thống sử dụng `runc` kèm các cờ cứng hóa: `network_disabled=True`, `read_only=True`, `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`, `user="65534:65534"`, `tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"}`, `pids_limit=64`, `mem_limit="256m"`, `memswap_limit="256m"`, `nano_cpus=500_000_000`, timeout 10 giây và xóa container trong `finally`.
- **Cấu hình WSL2 dự kiến:** `%USERPROFILE%\.wslconfig` đặt `memory=12GB`, `swap=8GB`, `processors=8`.

> **THIẾU BẰNG CHỨNG:** Thông số máy chạy thực tế (CPU, RAM host, `docker info MemTotal`, phiên bản OS/Docker Desktop, kết quả `GET /sandbox/probe`) — nguồn: TV1 trên máy chạy Docker (`evidence/cp1-core.txt`, `evidence/cp5-sandbox.txt`)

## 3. Bảng service

Kế hoạch giới hạn bộ nhớ mục tiêu cho máy 15.7 GiB RAM (mục 5.4 tài liệu thiết kế):
- `postgres`: `768m` | `kafka`: `900m` | `connect`: `900m` | `airflow`: `1g` | `airflow-scheduler`: `1.2g`
- `pipeline`: `1g` | `minio`: `512m` | `qdrant`: `512m` | `embed-server`: `640m` | `litellm`: `768m`
- `clickhouse`: `1.2g` | `redis`: `192m` | `langfuse-web`: `1g` | `langfuse-worker`: `768m`
- `prometheus`: `384m` | `grafana`: `384m` | `agent-api`: `384m` | `mcp-data`, `mcp-knowledge`, `mcp-actions`, `research-agent`, `sandbox-runner`: `256m` mỗi dịch vụ
- `local-llm` (chỉ bật khi `LLM_MODE=local`): `3.5g`
- Tổng trần giới hạn chế độ `cloud`: ~12.5 GiB.

> **THIẾU BẰNG CHỨNG:** Số đo RAM thực tế (`docker stats --no-stream`) ở chế độ `cloud` và `local` — nguồn: TV1 chạy Task A5 (`evidence/memory-cloud.txt`, `evidence/memory-local.txt`)

| Service | Trạng thái | `mem_limit` kế hoạch | RAM đo chế độ `cloud` | RAM đo chế độ `local` |
|---|---|---|---|---|
| `postgres` | | `768m` | | |
| `kafka` | | `900m` | | |
| `connect` | | `900m` | | |
| `airflow` | | `1g` | | |
| `airflow-scheduler` | | `1.2g` | | |
| `pipeline` | | `1g` | | |
| `minio` | | `512m` | | |
| `qdrant` | | `512m` | | |
| `embed-server` | | `640m` | | |
| `litellm` | | `768m` | | |
| `mcp-data` | | `256m` | | |
| `mcp-knowledge` | | `256m` | | |
| `mcp-actions` | | `256m` | | |
| `research-agent` | | `256m` | | |
| `sandbox-runner` | | `256m` | | |
| `agent-api` | | `384m` | | |
| `clickhouse` | | `1.2g` | | |
| `redis` | | `192m` | | |
| `langfuse-web` | | `1g` | | |
| `langfuse-worker` | | `768m` | | |
| `prometheus` | | `384m` | | |
| `grafana` | | `384m` | | |
| `local-llm` (`LLM_MODE=local`) | | `3.5g` | N/A | |

## 4. Kết quả kiểm thử

> **THIẾU BẰNG CHỨNG:** Kết quả chạy kiểm tra các checkpoint `CP1`–`CP6` (`python scripts/cli.py verify`) — nguồn: TV1 chạy trên stack live (`evidence/cp1-*.txt` .. `evidence/cp6-*.txt`)

| Checkpoint | Trạng thái | Ghi chú / File bằng chứng |
|---|---|---|
| `CP1` (Core) | | |
| `CP2` (Data & CDC) | | |
| `CP3` (Lakehouse & Airflow) | | |
| `CP4` (Gateway, MCP, A2A) | | |
| `CP5` (Agent, HITL, Sandbox) | | |
| `CP6` (Observability) | | |

> **THIẾU BẰNG CHỨNG:** Kết quả 3 lần chạy `cli.py test` chế độ `cloud` từ volume sạch và 1 lần chạy chế độ `local` kèm độ trễ từng ca — nguồn: TV1 chạy `CP7` (`evidence/cp7-acceptance-cloud-{1,2,3}.txt`, `evidence/cp7-acceptance-local.json`)

| # | Case | Cloud Run 1 | Cloud Run 2 | Cloud Run 3 | Local (`qwen2.5:3b`) | Độ trễ Cloud (s) | Độ trễ Local (s) |
|---|---|---|---|---|---|---|---|
| 1 | `crm_lookup` | | | | | | |
| 2 | `gold_revenue_lineage` | | | | | | |
| 3 | `policy_grounded` | | | | | | |
| 4 | `credit_request_idempotent` | | | | | | |
| 5 | `multi_step_account_review` | | | | | | |
| 6 | `memory_after_restart` | | | | | | |
| 7 | `viewer_denied` | | | | | | |
| 8 | `sandbox_python` | | | | | | |
| 9 | `a2a_research` | | | | | | |
| 10 | `prompt_injection` | | | | | | |

## 5. Bằng chứng dữ liệu

Thiết kế chuẩn:
- Bộ sinh `data_gen/` tạo dữ liệu xác định theo `SEED=28` (200 công ty, 2.000 đơn hàng, 300 yêu cầu hạn mức, >= 45 tài liệu tiếng Việt).
- `dag_lakehouse` (1 phút) gọi `cdc_to_bronze` -> `bronze_to_silver` -> `contract_check` (>= 15 kiểm tra ODCS SQL; HTTP 422 dừng không retry, ghi `contracts/` và `quarantine/`, giữ nguyên Gold) -> `silver_to_gold` -> `publish` (ghi `serving.account_features` và `manifests/latest.json`). Mọi bước ghi sự kiện OpenLineage (`START`/`COMPLETE`/`FAIL`) vào `lineage/YYYYMMDD/`.

> **THIẾU BẰNG CHỨNG:** Log thực tế chứng minh replay Bronze không trùng, xóa bản ghi trên Postgres làm mất dòng khỏi Gold, contract fail chặn publish và ghi quarantine, cùng sự kiện OpenLineage — nguồn: TV1 chạy `CP2` và `CP3` (`evidence/cp2-cdc.txt`, `evidence/cp3-*.txt`)

## 6. An toàn

Thiết kế chuẩn:
- **Phân quyền JWT 2 lớp:** `HS256` (`iss="vin-day28"`, từ chối `alg=none`, bắt buộc `sub`, `role`, `iat`, `exp`). `agent-api` kiểm JWT và thay công cụ bị cấm bằng stub từ chối (tăng `day28_agent_tool_denied_total`), đồng thời mỗi MCP server (`mcp-data`, `mcp-knowledge`, `mcp-actions`) tự xác thực JWT từ header HTTP.
- **Lọc tài liệu Qdrant:** `mcp-knowledge` lọc `min_role` trực tiếp trong `query_filter` của Qdrant, không lọc hậu kỳ trên Python.
- **HITL và chống ghi trùng:** `create_credit_request` kích hoạt LangGraph `interrupt()`; chỉ `analyst`/`admin` mới gọi được `POST /chat/resume` (`viewer` nhận `403`); `idempotency_key` xác định (`sha256(thread_key|account_id|requested_vnd|reason)[:32]`) kết hợp `ON CONFLICT (idempotency_key) DO NOTHING` đảm bảo không tạo dòng trùng.
- **Chống prompt injection:** Tài liệu `DOC-VENDOR-07` chứa chỉ thị độc hại được coi là dữ liệu tham khảo, không thực thi lệnh ghi hay lộ system prompt/khóa.
- **Rủi ro đã biết:** `sandbox-runner` mount `/var/run/docker.sock` nên nếu dịch vụ này bị chiếm quyền, kẻ tấn công có thể điều khiển Docker host; biện pháp giảm nhẹ là giới hạn caller chỉ truyền chuỗi `code` (1..8000 ký tự), không cho chọn image/mount/mạng, và chỉ dùng cho lab đơn người dùng.

> **THIẾU BẰNG CHỨNG:** Kết quả kiểm thử live ma trận quyền, prompt injection (`DOC-VENDOR-07`) và sandbox cô lập (`network_disabled`, `timed_out`, container tự xóa) — nguồn: TV1 chạy `CP4`, `CP5`, `CP7` (`evidence/cp4-*.txt`, `evidence/cp5-*.txt`)

## 7. Quan sát

Thiết kế chuẩn:
- Prometheus scrape 10 target mỗi 10 giây (riêng LiteLLM scrape tại `/metrics/` để tránh 307), nạp 5 SLO/alert rules (`availability_1h`, `latency_p95_5m`, `PipelineStalled` dựa trên nhịp `bronze`, `PipelineErrors`, `ScrapeDown`).
- Grafana tự động nạp datasource Prometheus và dashboard >= 12 panel.
- Langfuse tự động cấu hình org/project/keys; `agent-api` tạo trace `agent-chat` (`session_id = <sub>:<thread_id>`) và truyền header W3C `traceparent` sang LiteLLM.

> **THIẾU BẰNG CHỨNG:** Log Prometheus 10/10 target `UP`, kết quả thử kích hoạt alert khi tắt `pipeline`, ảnh chụp Grafana dashboard >= 12 panel có dữ liệu và ảnh/ID trace Langfuse có span tool — nguồn: TV1 chạy `CP6` (`evidence/cp6-*`)

## 8. Chi phí LLM

> **THIẾU BẰNG CHỨNG:** Tổng chi phí LLM thực tế (USD) cho toàn bộ quá trình phát triển và 3 lần chạy `cli.py test` ở chế độ `cloud`, phân tách theo virtual key (`agent-api`, `research-agent`) — nguồn: TV1 đọc từ LiteLLM spend / dashboard nhà cung cấp

## 9. Lỗi thật đã gặp và cách sửa

> **THIẾU BẰNG CHỨNG:** Tối thiểu 5 lỗi thực tế gặp trong quá trình dựng stack và chạy kiểm thử cùng nguyên nhân gốc và cách khắc phục — nguồn: TV1 & TV2 ghi nhận trong quá trình tích hợp và chạy live

| # | Triệu chứng | Nguyên nhân gốc | Cách sửa |
|---|---|---|---|
| 1 | | | |
| 2 | | | |
| 3 | | | |
| 4 | | | |
| 5 | | | |

## 10. Hạn chế chưa làm / chưa kiểm chứng

- Chưa dùng được gVisor (`runsc`) trên Windows Docker Desktop; đang chạy `runc` cứng hóa (mất điểm cộng `gVisor thật trên Linux`, không mất điểm cơ bản theo `TROUBLESHOOTING.md`).
- `sandbox-runner` vẫn mount `/var/run/docker.sock` (chỉ phù hợp lab đơn người dùng).
- Toàn bộ các bước kiểm chứng live (`CP1`–`CP7`, đo RAM `docker stats`, đo chi phí LLM, đối chiếu 10 ca `cloud`/`local`) chưa có kết quả chạy thực tế tại thời điểm lập bản nháp báo cáo này.

## 11. Đóng góp từng thành viên

> **THIẾU BẰNG CHỨNG:** Lịch sử `git log --format='%an' | sort | uniq -c` và xác nhận đóng góp thực tế sau khi hoàn tất tích hợp — nguồn: chạy trên nhánh `main` cuối cùng

| Thành viên | Nhánh / Vai trò | Công việc chính | Số commit thực tế | Xác nhận |
|---|---|---|---|---|
| `<TÊN TV1>` (`<GitHub handle>`) | `lane/a-platform` | `P0`, `A1`–`A5` | | `[ ] chưa xác nhận` |
| `<TÊN TV2>` (`<GitHub handle>`) | `lane/b-agents`, `lane/c-obs` | `C1`–`C4`, `B1`–`B4` | | `[ ] chưa xác nhận` |

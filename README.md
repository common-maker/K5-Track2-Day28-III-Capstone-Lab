# Day 28 · Trợ lý dữ liệu doanh nghiệp

Trợ lý tiếng Việt tra cứu CRM, đơn hàng, doanh thu Gold và chính sách nội bộ. Mọi đề nghị cấp tín dụng cần người có quyền phê duyệt trước khi ghi vào ERP.

**Mai Xuân Khang** (KhangMai123) phụ trách nền tảng và tích hợp. **Nguyễn Văn Hậu** (common-maker) là chủ repo, phụ trách agent, quan sát và bộ nghiệm thu. [Phân công và MSSV](TEAM.md) · [Báo cáo](submission/REPORT.md) · [Bằng chứng](evidence/) · [API](docs/API-SPEC.md)

## Khởi động local từ máy mới

Cần Git, Python 3.13, Docker Desktop chạy Linux containers với Compose v2 trở lên và ít nhất 11 GiB RAM cấp cho Docker. Lần đầu cần Internet để tải image, embedding và Qwen. Chạy PowerShell tại thư mục cha của repo. Không cần khóa cloud.

```powershell
git clone https://github.com/common-maker/K5-Track2-Day28-III-Capstone-Lab.git
Set-Location K5-Track2-Day28-III-Capstone-Lab
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$py = '.\.venv\Scripts\python.exe'
& $py scripts/cli.py switch local
& $py scripts/cli.py status
& $py scripts/cli.py verify
& $py scripts/cli.py test --seed 28 --json evidence/run.json
```

Chờ hai DAG lakehouse và documents xuất bản dữ liệu đầu tiên. Chạy tuần tự vì CP6 thử dừng pipeline rồi khởi động lại, còn ca 6 khởi động lại agent-api. Trên PowerShell dùng `& $py scripts/cli.py stop` khi muốn dừng. Dùng `& $py -m pytest tests/unit -q` để chạy kiểm thử đơn vị.

## Mô hình và thông tin đăng nhập

CLI tạo .env cục bộ. Dùng ANALYST_PASSWORD hoặc VIEWER_PASSWORD cho /auth/login, GRAFANA_ADMIN_PASSWORD cho Grafana và LANGFUSE_INIT_USER_PASSWORD cho Langfuse. Không chia sẻ .env hoặc .llm.env. Chế độ local dùng qwen2.5:3b với LOCAL_LLM_GPU=auto, có thể chọn cpu hoặc gpu. Embedding đa ngôn ngữ chạy trên CPU qua FastEmbed, ONNX và alias embed 384 chiều.

Chế độ cloud cần tệp .llm.env chứa LLM_API_KEY và LLM_MODEL theo tên model LiteLLM của nhà cung cấp. Chạy `& $py scripts/cli.py switch cloud` khi đã cấu hình và chấp nhận chi phí. Trên máy dùng Make với môi trường Python đã kích hoạt, `make up` mặc định dùng cloud khi chưa có .env. Dùng `make switch MODE=local` để chọn local, sau đó `make verify` và `make test`.

## Bảng cổng dịch vụ (`127.0.0.1` only)

Mọi cổng chỉ bind về `127.0.0.1`, không mở ra mạng ngoài:

| Dịch vụ | Cổng host | Giao thức / Ghi chú |
|---|---|---|
| `agent-api` | `127.0.0.1:28101` | FastAPI (`/chat`, `/chat/resume`, `/auth/login`, `/tools/call`, `/metrics`) |
| `airflow` | `127.0.0.1:28102` | Airflow Web UI (`lakehouse` 1 phút, `documents` 10 phút) |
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

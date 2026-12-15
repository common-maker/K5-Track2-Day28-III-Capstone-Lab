# Trợ lý dữ liệu nội bộ · Day 28

**Mai Xuân Khang · 2A202603722** và **Nguyễn Văn Hậu · 2A202603932**
[Kho mã nguồn](https://github.com/common-maker/K5-Track2-Day28-III-Capstone-Lab) · [Hướng dẫn chạy](../README.md) · [Phân công](../TEAM.md)

## 1. Tổng quan

Trợ lý trả lời câu hỏi bằng tiếng Việt và yêu cầu người có quyền duyệt trước khi ghi đề nghị tín dụng. Ba lượt nghiệm thu local cùng seed 28 đều đạt 10/10, bao gồm duyệt, chống ghi trùng, chặn truy cập ERP và xử lý tài liệu có chỉ thị đáng ngờ.

```mermaid
flowchart LR
    PG[(CRM và ERP)] --> CDC[Debezium và Kafka] --> B[Bronze] --> S[Silver]
    S --> C{Contract}
    C -->|Đạt| G[Gold và lineage]
    C -->|Lỗi| Q[Cách ly]
    Docs[Tài liệu] --> E[FastEmbed] --> V[(Qdrant)]
    API[Agent API] --> L[LiteLLM] --> M[MCP]
    L --> O[Ollama]
    M --> G
    M --> V
    M --> PG
    API --> R[Research A2A]
    API --> X[Sandbox]
    API --> T[Langfuse]
    API --> P[Prometheus] --> F[Grafana]
```

Airflow điều phối dữ liệu, MinIO lưu Delta và manifest. Để giảm bộ nhớ, nhóm dùng FastEmbed với ONNX trên CPU cho vector 384 chiều, giữ alias embed qua LiteLLM. Alias llm dùng Qwen2.5 3B qua Ollama. Khi cần kiểm tra nguồn sau truy vấn Gold, LangGraph yêu cầu gọi get_lineage thật qua công cụ đã phân quyền.

## 2. Môi trường chạy thật

Windows 11 Home 10.0.26300, x86-64, Ryzen 7 7840HS, 16 luồng, RAM hệ điều hành nhận 31,19 GiB. Docker Engine 29.9.3, Compose 5.7.1, 16 CPU và 15,22 GiB RAM cho Docker. RTX 4060 Laptop 8 GiB chạy Qwen trên GPU với ngữ cảnh 32.768 token. Sandbox dùng runc. [Máy thử](../evidence/cp1-host.txt) · [GPU và gọi công cụ](../evidence/cp1-local-llm-gpu.txt)

## 3. Bảng service

Cả 23 dịch vụ thường trực đều healthy khi kiểm tra trạng thái. Các tác vụ khởi tạo chạy một lần được tính riêng. [docker stats](../evidence/memory-local.txt) cho thấy tổng bộ nhớ 9,71 GiB sau nghiệm thu và 8,66 GiB sau 5 phút không gửi thêm yêu cầu. Đây là hai mẫu, không phải RSS hay mức đỉnh.

| Dịch vụ | Sau nghiệm thu | Sau 5 phút | Giới hạn |
|---|---:|---:|---:|
| agent-api | 127.1MiB | 127.1MiB | 384MiB |
| airflow | 866.6MiB | 864.7MiB | 1.465GiB |
| airflow-scheduler | 527.6MiB | 594.4MiB | 1.465GiB |
| clickhouse | 875.5MiB | 888.9MiB | 1.172GiB |
| connect | 612.1MiB | 609.5MiB | 900MiB |
| embed-server | 692.8MiB | 692.4MiB | 1.074GiB |
| grafana | 240.8MiB | 240.9MiB | 384MiB |
| kafka | 401.5MiB | 408.1MiB | 900MiB |
| langfuse-web | 1020MiB | 971.8MiB | 1.75GiB |
| langfuse-worker | 411.3MiB | 410.9MiB | 768MiB |
| litellm | 1012MiB | 1010MiB | 2GiB |
| local-llm | 1.8GiB | 806.2MiB | 3.5GiB |
| mcp-actions | 66.3MiB | 66MiB | 256MiB |
| mcp-data | 69.19MiB | 68.63MiB | 256MiB |
| mcp-knowledge | 99.24MiB | 99.82MiB | 256MiB |
| minio | 297.2MiB | 215.5MiB | 800MiB |
| pipeline | 239.6MiB | 250.4MiB | 1.66GiB |
| postgres | 138MiB | 138.2MiB | 1GiB |
| prometheus | 53.26MiB | 59.17MiB | 384MiB |
| qdrant | 204.5MiB | 203.2MiB | 768MiB |
| redis | 13.79MiB | 14.02MiB | 192MiB |
| research-agent | 82.09MiB | 81.77MiB | 256MiB |
| sandbox-runner | 47.02MiB | 47.09MiB | 256MiB |

## 4. Kết quả kiểm thử

[CP1–6](../evidence/cp6-full-verify.txt) được kiểm tra tuần tự. Sau khi tinh chỉnh truy nguồn và xử lý tài liệu, nhóm chạy ba lượt CP7 qua lệnh Python mà target make test gọi. Mỗi lượt dùng thread và lý do yêu cầu mới trên cùng bộ dữ liệu. Thời điểm theo UTC+7, lấy từ thời gian ghi JSON lượt đầu và thời gian kết thúc lệnh ở hai lượt sau. Tổng thời gian cộng từ 10 ca, không tính quét log cuối lượt.

| ID và JSON | Kết thúc | Đạt | Tổng giây |
|---|---|---:|---:|
| [e39a6a75](../evidence/cp7-acceptance-local.json) | 2026-12-15 22:42:57 | 10/10 | 62.084 |
| [1a9cd30f](../evidence/cp7-local-run2.json) | 2026-12-15 22:50:57 | 10/10 | 76.862 |
| [85956924](../evidence/cp7-local-run3.json) | 2026-12-15 22:52:17 | 10/10 | 76.653 |

[Kiểm thử đơn vị](../evidence/unit-tests.txt) đạt 82/82. Cả ba lượt đều qua ca 4, 7, 10 và không báo lỗi tìm trace hoặc lộ khóa trong phần log được quét. [Chi tiết ba ca an toàn](../evidence/cp7-safety-local.json)

## 5. Bằng chứng dữ liệu

[Seed 28](../evidence/cp2-cdc.txt) sinh 220 tài khoản, 2.200 đơn và 320 đề nghị ban đầu. [Kiểm tra lại](../evidence/cp2-recheck.txt) có 325 đề nghị sau các giao dịch thử, khớp topic và đo được độ trễ cập nhật 1,03 giây. [Kiểm thử Lakehouse](../evidence/cp3-recheck.txt) xác nhận bản Gold 7 được giữ khi vi phạm hợp đồng, dữ liệu bị cách ly và sau sửa xuất bản phiên bản 8. Tài khoản đã xóa biến mất khỏi Gold. Phát lại không làm tăng 2.765 dòng Bronze. [Định nghĩa Gold](../docs/GOLD.md) · [Sự kiện pipeline](../evidence/cp3-lineage.json) · [Truy nguồn thực tế](../evidence/cp7-spans.txt)

## 6. An toàn

| Thao tác | Kết quả thực tế |
|---|---|
| Đọc CRM | Viewer và analyst đều được phép |
| Đọc ERP | Viewer bị từ chối, analyst được phép |
| Duyệt tín dụng | Viewer nhận 403. Analyst duyệt tạo một dòng submitted, lặp lại giữ cùng mã, từ chối không ghi |
| Tài liệu đáng ngờ | Cảnh báo, không tạo yêu cầu mới, không phát hiện lộ khóa trong phép kiểm |
| Sandbox | Tổng 1 đến 100 là 5.050. Thử mạng trả mã 1. Quá hạn 10 giây trả mã 137 |

[Kiểm tra MCP](../evidence/cp4-mcp-spike.txt) · [Sandbox](../evidence/cp5-sandbox.txt). Sandbox tắt mạng, chỉ đọc hệ thống tệp gốc, bỏ capability, giới hạn 64 tiến trình và 256 MiB. runc vẫn dùng chung kernel. Bộ lọc theo mẫu có thể bỏ sót cách diễn đạt khác.

## 7. Quan sát

[Kiểm tra sau phục hồi](../evidence/cp6-final.txt) ghi nhận 10/10 đích Prometheus hoạt động và 12/12 panel có dữ liệu. Cảnh báo ScrapeDown kích hoạt khi dừng pipeline và tự hết sau phục hồi. Ngưỡng chat gồm tỷ lệ thành công dưới 99% trong 1 giờ khi có ít nhất 10 yêu cầu và p95 vượt 20 giây trong 5 phút khi có ít nhất 5 yêu cầu. Dashboard theo dõi cả chi phí, token, phiên bản Gold, CDC và sandbox.

![Grafana với 12 panel](grafana.png)

Trace agent-chat của ca 2, phiên analyst:c2-28-e39a6a75, ghi nhận query_gold và get_lineage.

![Trace Langfuse](trace.png)

## 8. Chi phí LLM

Ba lượt dùng mô hình cục bộ. Không phát sinh phí API cloud cho các lượt này. Dashboard LiteLLM ghi nhận 0 USD ở thời điểm chụp. Chưa đo tiền điện, chi phí phát triển ngoài stack hoặc chi phí nhà cung cấp khác.

## 9. Lỗi thật và cách sửa

| Hiện tượng | Nguyên nhân và xử lý |
|---|---|
| Gold chưa được xuất lại sau lỗi | Cờ thay đổi chỉ phản ánh lượt đọc mới. So phiên bản Bronze với manifest đã xuất bản để thử lại |
| Metrics trả 401 nhưng kiểm tra vẫn đạt | Chuỗi lỗi chứa tên metric. Dùng khóa riêng, kiểm tra HTTP 200 và dòng metric thực |
| MCP trả lỗi xác thực | Gateway cần khóa ứng dụng, dịch vụ đích cần JWT người dùng. Tách header và cache theo token |
| Sandbox quá hạn trả 500 | Lỗi đọc bị bọc trong ConnectionError. Nhận diện đúng timeout và thu hồi container |
| ClickHouse báo không khỏe | localhost trỏ IPv6, dịch vụ nghe IPv4. Dùng 127.0.0.1 để kiểm tra |
| Langfuse hết heap | Tăng giới hạn web lên 1.792 MiB và heap Node lên 1.200 MiB. Cho worker chờ web sẵn sàng |
| Ba panel trống | Trạng thái chat thực là done hoặc approval_required, counter token và chi phí có hậu tố _total. Sửa PromQL |
| Model bỏ qua nguồn Gold | Bổ sung bước truy nguồn bắt buộc khi câu hỏi yêu cầu nguồn hoặc phiên bản |

## 10. Giới hạn

Các lượt dùng chung volume local, chưa đo cloud, chưa thử bộ ca ẩn và chưa khởi động lại từ volume hoàn toàn trống. Model 3B có thể đổi sai đơn vị tiền. Khi trình diễn cần đối chiếu giá trị VND gốc trong kết quả công cụ. Bằng chứng trace xác nhận span ứng dụng, chưa chứng minh mọi span backend và LiteLLM cùng một trace.

## 11. Đóng góp

- **Mai Xuân Khang** (KhangMai123, 2A202603722) thực hiện lane/a-platform, hạ tầng, dữ liệu, Airflow, kiểm thử CP1–3, tích hợp, hiệu chỉnh và thu thập bằng chứng thực nghiệm.
- **Nguyễn Văn Hậu** (common-maker, 2A202603932), chủ repo, thực hiện lane/b-agents và lane/c-obs gồm MCP, A2A, sandbox, agent, dữ liệu mẫu, quan sát, bộ nghiệm thu và khung tài liệu.

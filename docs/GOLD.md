# Quy ước Gold

Với mỗi tài khoản, `confirmed_total_vnd` là tổng `amount_vnd` của các đơn có trạng thái `confirmed` hoặc `paid`. `confirmed_orders_count` đếm cùng tập đơn. `open_credit_requests_count` đếm yêu cầu `submitted`. Tài khoản không có đơn phù hợp nhận tổng và số lượng bằng 0.

API đọc các phiên bản Delta được ghi trong `manifests/latest.json`. Bản Gold đang xây dựng chưa được đưa vào kết quả truy vấn.

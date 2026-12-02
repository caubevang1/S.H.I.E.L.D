# TrustPay-Arena (Cô lập cục bộ)

Thư mục này chứa hạ tầng kiểm thử đối chứng **Security Arena (Shield OFF vs. Shield ON)** chạy hoàn toàn cục bộ trên dữ liệu tổng hợp.

- **Quy tắc cô lập tuyệt đối:**
  1. Không import hoặc dùng chung database/network/credentials với `TrustPay-Backend/`.
  2. Không đóng gói `TrustPay-Arena/` vào Docker image hoặc `compose.demo.yml` của bản demo công khai.
  3. Chế độ `REPLAY` chạy không Internet; chế độ `LLM_LIVE` chỉ bật khi đã xác nhận cô lập và dùng API key thử nghiệm riêng.
  4. Chuyển kết quả sang web theo **một chiều** duy nhất thông qua artifact tĩnh đã kiểm chứng và làm sạch `arena-report.v1.json`.

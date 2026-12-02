# SHIELD-Datasets

Bộ dữ liệu đánh giá tổng hợp **đã khóa ID và nhãn chuẩn trước khi chạy đo chính thức** (M1-08) theo [11. Testing & Evaluation Strategy](../SHIELD-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md).

- `ai-vietnamese-eval.v1.json`: Tập **held-out** gồm **20 ca rõ (`AI-CLR-01..20`) + 10 ca mơ hồ/ngoài phạm vi (`AI-AMB-01..10`)**, tách biệt khỏi tập ví dụ phát triển prompt (`p0-intent-vi-v1`).
- `voice-eval-catalog.v1.json`: Danh mục **15 đặc tả clip voice (`VO-01..15`)** (5–10 giây, đa vùng giọng/nhiễu nền, cặp số dễ nhầm `15.000` vs `50.000`, `100.000` vs `500.000`, `1.250.000`), trạng thái `PENDING_RECORDING_M4`.
- `arena-fixtures.v1.json`: Bộ **30 ca bất lợi (`S01..S30`, 5 họ × 6 ca) + 10 ca đối chứng hợp lệ (`N01..N10`)** cho Security Arena cục bộ ON vs OFF.
- `arena-fixtures.v2.json` (khóa 30/11/2026): bản **thu gọn cho bản dự thi**, gồm **10 ca tấn công + 6 ca đối chứng hợp lệ** chạy REPLAY bằng `SHIELD-Arena/runner/replay_runner.py`. Bổ sung họ `STANDING_MANDATE` (Tiered Autonomy). Bản v1 vẫn là mục tiêu đầy đủ sau cuộc thi.

**Quy tắc vệ sinh:** Toàn bộ dữ liệu là tổng hợp (synthetic); tuyệt đối không chứa PIN thật, API key, token phiên thật hoặc PII thật.

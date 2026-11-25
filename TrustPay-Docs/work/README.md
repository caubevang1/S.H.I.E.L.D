# Work — Nhật ký công việc hằng ngày

Thư mục này tổng hợp việc đã làm, bằng chứng, việc đang vướng và việc bàn giao của từng ngày. Dùng nhật ký để trả lời **hôm nay đã tạo ra gì, điều gì còn chưa được kiểm chứng và ngày mai làm gì trước**. Phạm vi, thiết kế và quyết định đã thống nhất vẫn nằm trong [bộ tài liệu chính](../README.md); không duy trì hai bản đặc tả song song.

## Nhật ký

| Ngày | Mốc theo kế hoạch | Nội dung |
|---|---|---|
| [Day 1 — 24/11/2026](day1/README.md) | M0 — Scope & PoC | Bộ tài liệu nền, PoC M0 đạt 6/6 và bàn giao M1. |
| [Day 2 — 25/11/2026](day2/README.md) | M1 — Foundations | Hoàn thiện thiết kế mục 12–13, đồng bộ SSOT, triển khai & nghiệm thu 4/4 M1 (`M1-01`–`M1-08`), dựng stack AWS nền. |
| [Day 3 — 26/11/2026](day3/README.md) | M2 — Protected transfer | Hoàn tất & nghiệm thu 4/4 M2 (`M2-01`–`M2-06`): chuyển tiền bảo vệ trên PG16, FE live API, `E2E-01`/`E2E-02` và smoke HTTPS EC2 (`TRUSTPAY_PUBLIC_CONFIRM_ENABLED=false`, `mock`). |
| [Day 4 — 27/11/2026](day4/README.md) | M3 — AgentShield | Hoàn tất & nghiệm thu 5/5 Gate M3 (`M3-01`–`M3-07`): 38/38 pytest PG16, 8/8 Playwright E2E, FE build sạch, và `smoke-https.sh --verify-confirm` pass 18/18 checks trên EC2 (`TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true`, `mock`). |
| [Day 5 — 28/11/2026](day5/README.md) | M4 — Voice & biến thể | Hoàn tất code & kiểm chứng local M4 (`M4-01`–`M4-06`: `47/47 pytest` PG16 `0003`, `12/12 Playwright E2E`, `next build` sạch) và **Live Gate Gemini/Azure** (`LLM=gemini-3.5-flash-lite minimal` 5/5 `1.4s p50`, `STT=gemini-4-hydrogen budget=0` 5/5 `3.5s p50`, `Azure TTS` 4/4); mở rộng `smoke-https.sh --verify-m4` (còn chờ Operator xác nhận tier/ngân sách, rollout EC2 `live` & smoke mic Chrome HTTPS). |

Mốc trong bảng là kế hoạch, không phải trạng thái nghiệm thu. Đối chiếu [Master Timeline](../14.%20Master%20timelines.md) và [Resource & Staffing Plan](../15.%20Resource%20%26%20Staffing%20Plan.md) khi chuyển mốc hoặc đổi người phụ trách.

## Cách ghi mỗi ngày

1. **Đầu ngày:** Tạo `dayN/README.md` nếu chưa có và thêm liên kết vào bảng trên. Ghi ngày theo UTC+7, mốc liên quan và các đầu ra ưu tiên. `dayN` là số thứ tự nhật ký; M0–M8 là mốc kế hoạch, không nhất thiết trùng số ngày.
2. **Trong ngày:** Ghi đầu ra thực tế và dẫn tới tài liệu, commit, PR, CI hoặc báo cáo đã lọc. Phân biệt **Đã làm**, **Đang làm**, **Chưa chạy** và **Bị chặn**. Với việc bị chặn, ghi ảnh hưởng, người gỡ vướng và bước tiếp theo.
3. **Cuối ngày:** Tóm tắt thay đổi, ghi việc còn lại ưu tiên cho ngày sau kèm người nhận hoặc hẹn xác nhận. Nếu có quyết định đổi yêu cầu, hợp đồng hay kế hoạch, cập nhật tài liệu chính rồi dẫn link thay vì chỉ để trong nhật ký.

**Quy tắc bằng chứng:** “Đã viết thiết kế” không đồng nghĩa “đã triển khai”; chỉ ghi PoC/test đạt nếu có kết quả chạy. Không đưa secret, PIN, token, audio thô hoặc định danh phiên protected vào nhật ký và tệp đính kèm.

## Mẫu README cho một ngày

```markdown
# Day N — Chủ đề

Ngày: DD/MM/YYYY (UTC+7)
Mốc kế hoạch: Mx

## Mục tiêu trong ngày
- [ ] Việc ưu tiên — người phụ trách — đầu ra cần có

## Kết quả
- Trạng thái — đầu ra thực tế — liên kết bằng chứng

## Vướng mắc hoặc quyết định
- Vấn đề — tác động — người xử lý — bước tiếp theo

## Bàn giao ngày sau
- [ ] Việc ưu tiên — người nhận — điều kiện hoàn thành
```

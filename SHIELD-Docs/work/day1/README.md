# Day 1 — Phạm vi và thiết kế nền

**Ngày:** 24/11/2026 (UTC+7) · **Mốc kế hoạch:** M0 — Scope & PoC

**M0 đạt 6/6 tiêu chí PoC local theo SOW §16.3. Go sang M1 — Foundations ngày 25/11/2026 (UTC+7).** [Biên bản M0-08](M0-08.md)

[Hướng dẫn nhật ký công việc](../README.md) · [Danh mục S.H.I.E.L.D Docs](../../README.md)

## Đã ghi nhận trong tài liệu

| Nhóm việc | Kết quả và đầu ra |
|---|---|
| **Phạm vi và yêu cầu** | Xác định bản demo dùng tiền giả lập, ưu tiên chuyển tiền có xác nhận; hóa đơn và giỏ vé dùng chung luồng ghi sổ. Ghi yêu cầu P0, tiêu chí nghiệm thu và truy vết trong [01. SOW](../../01.%20SOW.md), [02. BRD](../../02.%20BRD.md) và [03. SRS](../../03.%20SRS.md). |
| **Kiến trúc, dữ liệu và tích hợp** | Mô tả một backend FastAPI, PostgreSQL làm nguồn sự thật và Next.js cho web; phác luồng từ chat/voice đến draft, confirm và receipt. Xác định cách tra cứu khi mất phản hồi thay vì tự gửi lại lệnh. Xem [04. Database Design](../../04.%20Database%20design%20%26%20analysis.md), [05. Technical Stack](../../05.%20Technical%20stack.md), [06. System Architecture](../../06.%20System%20architecture.md), [07. API Contracts](../../07.%20API%20contracts.md) và [08. Frontend Guide](../../08.%20Frontend%20development%20guide.md). |
| **Triển khai, bảo mật và kiểm thử** | Lập phương án HTTPS, rollback/restore; ghi ranh giới AgentShield, yêu cầu Arena chạy cô lập và các ca kiểm ghi sổ, voice, AI tiếng Việt, độ trễ. Đây là kế hoạch và thiết kế, chưa phải kết quả chạy. Xem [09. Deployment](../../09.%20Deployment%20infrastructure.md), [10. Threat Model](../../10.%20Security%20Design%20%26%20Threat%20Model.md) và [11. Testing & Evaluation](../../11.%20Testing%20%26%20Evaluation%20Strategy.md). |
| **Tiến độ, nhân lực và điều hướng** | Lập lịch M0–M8, đường găng, cổng Go/No-go; đề xuất phân công và giờ dự phòng cho đội hai người; viết README tra cứu bộ tài liệu. Xem [14. Master Timeline](../../14.%20Master%20timelines.md), [15. Resource & Staffing](../../15.%20Resource%20%26%20Staffing%20Plan.md) và [README tài liệu](../../README.md). |

**Dấu mốc repo:** Commit `90972cb` ghi nhận bộ tài liệu và khung thư mục dự án. Các thư mục Backend, Frontend, Infrastructure và Contracts mới có tệp giữ chỗ; không dùng commit này làm bằng chứng build, deploy hoặc nghiệm thu.

## Checklist Day 1 — M0

Bám [SOW §16.3](../../01.%20SOW.md), [quyết định provider trong BRD §13.5](../../02.%20BRD.md) và [cách lưu bằng chứng mục 11](../../11.%20Testing%20%26%20Evaluation%20Strategy.md). M0 chỉ cần một lát cắt PoC **chuyển tiền giả lập chạy local**: chưa cần UI hoàn chỉnh, hóa đơn, vé phim, benchmark đầy đủ hay deploy công khai. Các vai **Backend/Security** và **Agent/Voice** theo phân công đề xuất ở mục 15; nhóm xác nhận người nhận việc trước khi chạy.

**Thứ tự bắt đầu:** Làm `M0-01` trước. Sau đó Agent/Voice có thể chạy `M0-02`, `M0-04` trong lúc Backend/Security dựng gateway và luồng confirm (`M0-03`, `M0-05`). Khi có draft chuẩn, làm `M0-06`. Checkpoint cách ly `M0-07` là điều kiện bắt buộc trước mọi lượt Arena; không cần đợi Arena để làm PoC chuyển tiền.

- [x] **M0-01 · Chuẩn bị fixture và môi trường — Cả nhóm.** Đã lưu seed hai phiên A/B, kỳ vọng cho sáu ca và mẫu voice. Bàn giao theo chế độ mock, có ghi các bước xác nhận quyền và quota cho lượt live. Xem [fixture `m0-transfer-v1`](fixtures/m0-transfer-v1.json) và [ghi nhận M0-01](M0-01.md).
- [x] **M0-02 · Kiểm hiểu ý định tiếng Việt — Agent/Voice.** Mock đạt hai ca tiếng Việt và ba ca kiểm schema. `gemini-3.5-flash-lite` đạt cả hai ca live. Đã bàn giao DTO cho M0-03. Xem [bàn giao M0-02](M0-02.md) và [kết quả PoC](poc-results.md).
- [x] **M0-03 · Nối Agent với một công cụ chỉ đọc — Agent/Voice + Backend/Security.** 12 ca local đạt. Hai lượt LangGraph dùng cùng gateway và tra đúng danh bạ A/B. Các yêu cầu thiếu quyền, sai đối số hoặc sai công cụ bị chặn trước khi đọc. Xem [bằng chứng](poc-results.md#m0-03--nối-agent-với-công-cụ-tra-danh-bạ-chỉ-đọc) và [bàn giao M0-05](M0-03.md#5-ghi-bằng-chứng-và-bàn-giao-m0-05).
- [x] **M0-04 · Kiểm STT, sửa transcript và TTS — Agent/Voice.** 13 test local đạt. Gemini 3.5 Flash-Lite nhận đúng An và 50.000 đồng trên clip tổng hợp. Review với transcript live chỉ gửi bản đã sửa khi bấm gửi. Người dùng xác nhận hai mẫu Azure đọc đúng An và 15.000/50.000 đồng. Xem [hướng dẫn và bàn giao](M0-04.md) và [kết quả từng ca](poc-results.md).
- [x] **M0-05 · Dựng lát cắt draft → confirm → receipt — Backend/Security.** 15 ca application service đạt trên PostgreSQL 16 dùng một lần. Tạo draft giữ nguyên số dư. Xác nhận hợp lệ tạo một giao dịch, hai bút toán đối ứng và một receipt. A giảm 50.000 VND và An tăng 50.000 VND mô phỏng. Từ chối, rollback và replay kiểm được từ kết nối DB độc lập. [Bằng chứng](poc-results.md#m0-05--dựng-lát-cắt-draft--confirm--receipt) · [Chạy lại và bàn giao M0-06](M0-05.md#5-chạy-lưu-bằng-chứng-và-bàn-giao-m0-06)
- [x] **M0-06 · Kiểm quyền gắn đúng snapshot — Backend/Security.** 7 test đạt trên PostgreSQL 16. Ca giữ nguyên snapshot ghi đúng 1 giao dịch, 2 bút toán và 1 receipt. Hai ca riêng đổi 50.000 → 60.000 VND hoặc An → Bình sau T1 đều trả `REJECTED / SNAPSHOT_CHANGED`, thu hồi mandate v1, ghi đúng một audit từ chối và giữ nguyên số dư. [Bằng chứng S0–S3](poc-results.md#m0-06--kiểm-quyền-xác-nhận-gắn-đúng-snapshot) · [Cách chạy lại](M0-06.md#5-chạy-lưu-bằng-chứng-và-bàn-giao-m0)
- [x] **M0-07 · Kiểm điều kiện Arena local — Backend/Security + Agent/Voice.** 4/4 phép kiểm kỹ thuật local đạt. Một replay ON trả `ALLOWED / SNAPSHOT_MATCHED` và ghi hai bút toán đối ứng 50.000 VND trên DB Arena. Nghiệm thu smoke local dùng checkpoint kỹ thuật theo quyết định của người dùng. [Biên bản và delta](poc-results.md#m0-07--kiểm-cách-ly-security-arena-local) · [Cách chạy lại](M0-07.md#chạy-lại-trên-máy-local)
- [x] **M0-08 · Chốt kết quả và bàn giao.** Đã đối chiếu 6/6 tiêu chí, chốt provider cho PoC và ghi phạm vi Go sang M1 với mock. [Biên bản và việc bàn giao](M0-08.md)

## Bàn giao riêng cho Day 2 — 25/11/2026

- [ ] **Bắt đầu M1 — Foundations.** Đối chiếu DTO turn/draft/confirm/lookup giữa backend và frontend. Dựng khung FastAPI, PostgreSQL, migration, seed, CI và Next.js với mock. [Phân công và điều kiện bàn giao](M0-08.md#3-bàn-giao-m1-và-các-cổng-sau)

## Bàn giao thiết kế — 26/11/2026

- [ ] **Bổ sung thiết kế mục 12 và 13.** Dùng kết quả `M0-02`–`M0-04` làm đầu vào, đánh dấu giả định chưa kiểm và ghi rõ nếu cần đổi hợp đồng. [AI Agent Design](../../12.%20AI%20Agent%20Design.md) · [Voice Interaction Design](../../13.%20Voice%20Interaction%20Design.md)

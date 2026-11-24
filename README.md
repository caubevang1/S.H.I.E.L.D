# TrustPay AI & AgentShield

> **AI hỗ trợ con người giao dịch. AgentShield bảo vệ AI và quyền kiểm soát tài chính của con người.**

Prototype trợ lý giao dịch tài chính tiếng Việt (chat + voice push-to-talk) dự thi **MoMo Tech Contest 2026** (track chính **AI Assistant**, lĩnh vực bổ trợ **Cybersecurity**). Toàn bộ ví, VND, danh bạ, hóa đơn và merchant là dữ liệu mô phỏng trong sandbox; **không kết nối tiền thật, tài khoản thật hoặc API thanh toán của MoMo/ngân hàng**.

## Trạng thái dự án (25/11/2026)

- **Tài liệu thiết kế (01–15):** Hoàn thiện 15/15 tài liệu tại [`TrustPay-Docs/`](TrustPay-Docs/README.md).
- **Mốc M0 — Scope & PoC:** Đạt 6/6 tiêu chí PoC cục bộ (xem [Biên bản chốt M0-08](TrustPay-Docs/work/day1/M0-08.md) và [Kết quả PoC Day 1](TrustPay-Docs/work/day1/poc-results.md)).
- **Giai đoạn hiện tại:** Chuyển sang **M1 — Foundations** (25/11–02/12/2026; hạn nộp trước **21:00 ngày 03/12/2026, UTC+7**).

## Bản đồ thư mục Monorepo

| Thư mục | Trách nhiệm | Tài liệu chuẩn |
|---|---|---|
| `TrustPay-Docs/` | Bộ đặc tả 01–15, quyết định kiến trúc và nhật ký `work/` | [README tài liệu](TrustPay-Docs/README.md) |
| `TrustPay-Contracts/` | `public-openapi.yaml` (OpenAPI 3.1) và `schemas/` (JSON Schema 2020-12) | [07. API Contracts](TrustPay-Docs/07.%20API%20contracts.md) |
| `TrustPay-Backend/` | FastAPI Modular Monolith (Python 3.12, LangGraph 1.x, AgentShield, PostgreSQL 16/Alembic) và `poc/` | [04. DB](TrustPay-Docs/04.%20Database%20design%20%26%20analysis.md) · [06. Kiến trúc](TrustPay-Docs/06.%20System%20architecture.md) · [12. Agent](TrustPay-Docs/12.%20AI%20Agent%20Design.md) · [13. Voice](TrustPay-Docs/13.%20Voice%20Interaction%20Design.md) |
| `TrustPay-Frontend/` | Next.js 16 App Router (Shadcn Fintech base, TypeScript, Tailwind CSS v4, TanStack Query) | [08. Frontend Guide](TrustPay-Docs/08.%20Frontend%20development%20guide.md) |
| `TrustPay-Infrastructure/` | Docker Compose demo, Caddy HTTPS, script backup/restore S3 và runbook AWS EC2 | [09. Deployment](TrustPay-Docs/09.%20Deployment%20infrastructure.md) |
| `TrustPay-Arena/` | *(Khởi tạo M1/M5)* Security Arena ON/OFF cục bộ cô lập, không đóng gói vào image public | [10. Security](TrustPay-Docs/10.%20Security%20Design%20%26%20Threat%20Model.md) · [11. Testing](TrustPay-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |
| `TrustPay-Datasets/` | *(Khởi tạo M1/M5)* Fixture tổng hợp, bộ đánh giá 20+10 câu tiếng Việt, 12–20 clip voice và 30+10 ca Arena | [11. Testing & Evaluation](TrustPay-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |

## Ba ranh giới không được nới

1. **Chat/voice không cấp quyền ghi tiền:** AI chỉ đọc, báo giá và đề xuất draft qua `ToolGateway`; chỉ xác nhận tường minh trên **Trusted Draft Card** kèm Demo PIN và kiểm soát cuối của **AgentShield** mới được ghi sổ.
2. **Mất phản hồi confirm thì tra cứu, không tự gửi lại lệnh:** Chỉ đọc `GET /api/v1/transactions/{id}` hoặc `GET /api/v1/confirmations/status?operation=<OPERATION>` với `Idempotency-Key` cũ.
3. **Security Arena chỉ chạy cục bộ sau khi chứng minh cách ly:** Không triển khai runner hay toggle Shield OFF lên web; dashboard chỉ đọc artifact tĩnh đã làm sạch `arena-report.v1.json`.

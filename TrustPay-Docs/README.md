# TrustPay Docs

Đây là điểm bắt đầu để đọc và cập nhật tài liệu **TrustPay AI**, trợ lý giao dịch tiếng Việt qua chat và push-to-talk. AI làm rõ ý định và đề xuất bản nháp; người dùng xem lại và xác nhận; backend dùng **AgentShield** để kiểm quyền trước khi ghi sổ. Bản demo chỉ sử dụng ví và tiền mô phỏng, không kết nối hệ thống thanh toán thật.

**Cập nhật:** 25/11/2026. Bộ tài liệu mô tả đầy đủ phạm vi, thiết kế và kế hoạch P0 (15/15 mục đã hoàn thiện thiết kế; PoC M0 đạt 6/6 cục bộ theo [M0-08](work/day1/M0-08.md)). Có tài liệu không đồng nghĩa toàn bộ hệ thống đã triển khai hoặc đã nghiệm thu.

## Bản đồ thư mục Monorepo chuẩn

Các tài liệu sớm (SOW §15) dùng tên thư mục rút gọn (`backend/`, `frontend/`, `contracts/`, `security-arena/`, `datasets/`). **Khi triển khai code từ M1 trở đi, bắt buộc dùng đúng tên thư mục `TrustPay-*` sau:**

| Thư mục trong repo | Tương ứng SOW §15 | Nội dung |
|---|---|---|
| `TrustPay-Docs/` | `docs/` | Bộ tài liệu 01–15 và nhật ký `work/` |
| `TrustPay-Contracts/` | `contracts/` | `public-openapi.yaml`, `schemas/` |
| `TrustPay-Backend/` | `backend/` | FastAPI Modular Monolith, Alembic migrations, tests, `poc/` |
| `TrustPay-Frontend/` | `frontend/` | Next.js 16 (Shadcn Fintech base), Playwright E2E |
| `TrustPay-Infrastructure/` | `infrastructure/` | Compose demo, Caddyfile, backup/restore, hạ tầng Arena M0 (`arena/`) |
| `TrustPay-Arena/` | `security-arena/` | Runner ON/OFF cô lập (tách khỏi image/code protected backend) |
| `TrustPay-Datasets/` | `datasets/` | Fixture demo, bộ held-out AI 20+10, nhãn voice 12–20 clip, bộ Arena 30+10 |

## Đọc theo việc cần làm

| Bạn cần | Đọc theo thứ tự |
|---|---|
| Nắm mục tiêu, phạm vi demo và tiêu chí nghiệm thu | [01 — SOW](01.%20SOW.md) → [02 — BRD](02.%20BRD.md) → [03 — SRS](03.%20SRS.md) |
| Triển khai backend, giao dịch và API | [06 — Kiến trúc](06.%20System%20architecture.md) → [04 — CSDL](04.%20Database%20design%20%26%20analysis.md) → [07 — API Contracts](07.%20API%20contracts.md) → [10 — Bảo mật](10.%20Security%20Design%20%26%20Threat%20Model.md) |
| Làm AI Agent, chat, frontend hoặc voice | [12 — AI Agent Design](12.%20AI%20Agent%20Design.md) → [13 — Voice Interaction Design](13.%20Voice%20Interaction%20Design.md) → [07 — API Contracts](07.%20API%20contracts.md) → [08 — Frontend Guide](08.%20Frontend%20development%20guide.md). |
| Kiểm thử, chuẩn bị release hoặc vận hành demo | [11 — Testing & Evaluation](11.%20Testing%20%26%20Evaluation%20Strategy.md) → [09 — Deployment](09.%20Deployment%20infrastructure.md) → [14 — Timeline](14.%20Master%20timelines.md) |
| Xem ai phụ trách và khi nào cần bàn giao | [14 — Timeline](14.%20Master%20timelines.md) → [15 — Staffing](15.%20Resource%20%26%20Staffing%20Plan.md) |

## Danh mục tài liệu

| Mục | Dùng để tra cứu |
|---|---|
| [01. Scope of Work](01.%20SOW.md) | Mục tiêu, phạm vi, deliverables, mốc M0–M8 và tiêu chí nghiệm thu `AC-*`. |
| [02. Business Requirements](02.%20BRD.md) | Yêu cầu nghiệp vụ, ưu tiên P0/P1/P2 và quyết định nội bộ cho bản dự thi. |
| [03. Software Requirements](03.%20SRS.md) | Hành vi hệ thống, yêu cầu chất lượng và truy vết `SYS-*`, `Q-*`, `VT-*`. |
| [04. Database Design & Analysis](04.%20Database%20design%20%26%20analysis.md) | Mô hình PostgreSQL, bất biến `DB-*`, khóa, idempotency và đối soát sổ cái. |
| [05. Technical Stack](05.%20Technical%20stack.md) | Công nghệ theo lớp, lựa chọn kỹ thuật và điều kiện cần xác minh qua PoC. |
| [06. System Architecture](06.%20System%20architecture.md) | Ranh giới module, luồng dữ liệu, tích hợp và quyết định kiến trúc. |
| [07. API Contracts](07.%20API%20contracts.md) | Endpoint, DTO, mã lỗi, tra cứu khi chưa rõ kết quả confirm và hợp đồng artifact Arena. |
| [08. Frontend Development Guide](08.%20Frontend%20development%20guide.md) | Màn hình, component, luồng chat/voice và hướng dẫn tích hợp UI. Đối chiếu mục 07 trước khi dùng ví dụ API. |
| [09. Deployment Infrastructure](09.%20Deployment%20infrastructure.md) | Môi trường, CI/CD, HTTPS, rollout, backup/restore, rollback và đóng demo. |
| [10. Security Design & Threat Model](10.%20Security%20Design%20%26%20Threat%20Model.md) | Ranh giới tin cậy, đe dọa `T-*`, kiểm soát AgentShield và cổng an toàn. |
| [11. Testing & Evaluation Strategy](11.%20Testing%20%26%20Evaluation%20Strategy.md) | Ma trận VT/AC, kiểm thử ghi sổ, đánh giá AI/voice, Arena, độ trễ và bằng chứng Go/No-go. |
| [12. AI Agent Design](12.%20AI%20Agent%20Design.md) | Kiến trúc Hybrid Guarded LangGraph, strict Pydantic v2 schemas, 8-tool gateway, provenance, Privacy Guardian, tích hợp Gemini (`gemini-4-hydrogen` final / `gemini-3.5-flash-lite` PoC) và thiết kế Arena/đánh giá. |
| [13. Voice Interaction Design](13.%20Voice%20Interaction%20Design.md) | Luồng push-to-talk 8 trạng thái, `revision` guard chống race STT, đường ống kiểm định EBML/`ffprobe` WebM/Opus, TTS theo `responseId` chuẩn hóa số tiền & SSML escaping, fallback text và giao thức đánh giá voice. |
| [14. Master Timeline](14.%20Master%20timelines.md) | Đường găng, điều kiện qua từng mốc, quy tắc thu gọn và lịch nộp. |
| [15. Resource & Staffing Plan](15.%20Resource%20%26%20Staffing%20Plan.md) | Phân công đề xuất, năng lực, dự phòng, quyền truy cập và bàn giao. |

## Khi tài liệu khác nhau

- **Phạm vi và hành vi:** dùng SOW cho phạm vi bàn giao, BRD §13 cho các lựa chọn đã chốt cho bản dự thi và SRS để đối chiếu hành vi cần kiểm.
- **API và triển khai:** dùng mục 07 cho request/response, xác thực, xử lý lỗi và khôi phục confirm; mục 04 cho bất biến cơ sở dữ liệu; mục 09 cho vận hành. Ví dụ frontend cũ không thay hợp đồng API.
- **Ba ranh giới không được nới:** chat/voice không cấp quyền ghi tiền; mất phản hồi confirm thì **tra cứu**, không tự gửi lại lệnh; Arena ON/OFF chỉ chạy cục bộ sau kiểm cách ly, web chỉ đọc báo cáo đã làm sạch.

## Cập nhật và bàn giao

1. Sửa tài liệu quy định trực tiếp thay đổi trước, rồi đối chiếu các tài liệu phụ thuộc. Ví dụ: đổi contract thì cập nhật mục 07, ví dụ frontend và ca kiểm liên quan ở mục 11.
2. Giữ mã truy vết `AC-*` / `SYS-*` / `VT-*` nhất quán. Thay đổi P0, hợp đồng ảnh hưởng tương thích, luật ghi sổ hoặc bảo mật cần nhóm duyệt, ghi quyết định và cập nhật tiêu chí nghiệm thu liên quan.
3. Tách **kế hoạch**, **đã triển khai** và **đã kiểm chứng**. Chỉ ghi “đạt” khi có bằng chứng; không đưa secret, PIN, audio thô hoặc định danh phiên protected vào tài liệu hay báo cáo chia sẻ.

`work/` dùng cho ghi chú làm việc; quyết định đã thống nhất nên được ghi vào mục đánh số tương ứng. README này là bản đồ tài liệu; khi cần khởi chạy hoặc phát hành, đối chiếu lệnh, cấu hình và điều kiện tiên quyết trong mục 09 với những gì đã có trong repo.

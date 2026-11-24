# Day 2 — Nền tảng dự án (M1 — Foundations)

**Ngày:** 25/11/2026 (UTC+7) · **Mốc kế hoạch:** M1 — Foundations  
**Trạng thái:** **M1 — Passed (4/4 tiêu chí ra mốc đạt, Go sang M2 ngày 26/11/2026)**. Toàn bộ task `M1-01`–`M1-08` đã triển khai và kiểm chứng cục bộ bằng Mock Adapters; tài nguyên AWS/DNS/GHCR ghi nhận hạn trước smoke HTTPS M2 (26/11).

[Hướng dẫn nhật ký công việc](../README.md) · [Nhật ký Day 1 (M0)](../day1/README.md) · [Danh mục TrustPay Docs](../../README.md) · [Master Timeline](../../14.%20Master%20timelines.md) · [Staffing Plan](../../15.%20Resource%20%26%20Staffing%20Plan.md)

---

## 1. Đã hoàn thành trước khi mở code M1 (Đầu ngày 25/11/2026)

| Hạng mục | Trạng thái | Đầu ra và bằng chứng |
|---|---|---|
| **Chốt PoC M0 (6/6 tiêu chí SOW §16.3)** | Đã làm | 48 test + 44 subtest PoC backend đạt; Arena local đạt 4/4 checkpoint kỹ thuật + 1 replay ON. Xem [M0-08](../day1/M0-08.md) và [Kết quả PoC Day 1](../day1/poc-results.md). |
| **Hoàn thiện thiết kế mục 12 & 13** | Đã làm | Chốt kiến trúc Hybrid Guarded LangGraph, 6-intent strict Pydantic v2, 8-tool gateway, provenance L0–L3, `voiceRevision` guard và đường ống EBML/`ffprobe`/SSML. Xem [12. AI Agent Design](../../12.%20AI%20Agent%20Design.md) và [13. Voice Interaction Design](../../13.%20Voice%20Interaction%20Design.md). |
| **Đồng bộ SSOT toàn bộ 15 tài liệu & Monorepo map** | Đã làm | Chốt bản đồ thư mục `TrustPay-*`, đồng bộ [08. Frontend Guide v1.1](../../08.%20Frontend%20development%20guide.md) với [07. API Contracts v1.1](../../07.%20API%20contracts.md) (bỏ `/arena/runs`, dùng artifact tĩnh `arena-report.v1.json`, TTS theo `responseId`, tra cứu `GET /confirmations/status`), bổ sung cột DB M1 ở [04. Database Design](../../04.%20Database%20design%20%26%20analysis.md), và chốt hướng provider Google Gemini (`gemini-4-hydrogen` bản final / `gemini-3.5-flash-lite` PoC M0) + Azure Speech. |

---

## 2. Mục tiêu và Checklist Day 2 — M1

Bám [Master Timeline §14.2](../../14.%20Master%20timelines.md) và [Staffing Plan §15.3](../../15.%20Resource%20%26%20Staffing%20Plan.md) (kế hoạch **4,5 giờ A + 4,5 giờ B + 3 giờ dự phòng nhóm**). **Toàn bộ phát triển và CI ở M1 chạy bằng Mock Adapters** — không đưa API key thật vào PR CI và không mở đường ghi tiền công khai trong M1.

**Thứ tự ưu tiên (mở song song sớm):** Làm `M1-01` trước để khóa hợp đồng FE/BE. Ngay sau đó **A (Backend/Security/Deploy)** triển khai `M1-02 → M1-03 → M1-07`, song song **B (Agent/Voice/Frontend/Đánh giá)** triển khai `M1-04 → M1-05 → M1-06`. Cuối ngày cả nhóm chốt `M1-08` để Go sang **M2 — Protected transfer** (26/11).

### A. Khóa hợp đồng chung (Mở luồng song song)

- [x] **M1-01 · Chốt contract & ví dụ DTO chung — Cả nhóm (A chủ trì, B duyệt).** [Chi tiết M1-01](M1-01.md)
  - **Đầu ra:** `TrustPay-Contracts/public-openapi.yaml` (OpenAPI 3.1.0, đủ 17 route public P0, SHA-256 `0245dc4c...35e8af2`), 7 schema JSON Schema 2020-12 tại `TrustPay-Contracts/schemas/` (gồm `arena-report.v1.schema.json`) và 9 ví dụ tại `TrustPay-Contracts/examples/`.
  - **Điều kiện xong:** `tests/contract/test_contracts.py` (2/2) xác nhận đủ 17 route, không có `/arena/runs`, `/readyz` hay SSE; mọi ví dụ khớp schema.

### B. Luồng A — Backend, Database, Security & Infra Foundation

- [x] **M1-02 · Scaffold `TrustPay-Backend/` (FastAPI Modular Monolith) — A.** [Chi tiết M1-02](M1-02.md)
  - **Đầu ra:** `pyproject.toml`, `uv.lock`, khung `app/core/` + `app/modules/` + `app/api/`, `/healthz` tối giản, `/readyz` nội bộ, middleware `Origin` + `X-TrustPay-Request: web` + 32 KiB limit + `Cache-Control: no-store`, kiểm tĩnh `tests/architecture/test_import_boundaries.py`.
  - **Điều kiện xong:** `uv sync --locked`, `ruff check`, `mypy` (61 files), `pytest tests/architecture/` (2/2) pass 100%.

- [x] **M1-03 · PostgreSQL 16, Alembic revision nền, Roles & Demo Session Seed — A.** [Chi tiết M1-03](M1-03.md)
  - **Đầu ra:** Revision `0001_m1_foundations`, roles tách quyền `trustpay_migrator`/`trustpay_runtime`, seed 10.000.000 VND + 5 danh bạ (có 2 `Minh` trùng tên) + hóa đơn điện + cinema verified/unverified; 4 endpoint M1 (`POST /demo/sessions`, `POST /demo/reset`, `GET /wallet`, `GET /contacts`).
  - **Điều kiện xong:** `alembic upgrade head` từ PostgreSQL 16.11 rỗng + test tích hợp `VT-01` (`test_m1_session_pg.py`) pass 100% (cookie `__Host-trustpay_sid`, CSRF, reset thu hồi phiên cũ, 0 đọc chéo phiên, role runtime không DDL/không sửa xóa audit).

- [x] **M1-07 · Khởi động CI, khung `TrustPay-Infrastructure/` & `TrustPay-Arena/` — A.** [Chi tiết M1-07](M1-07.md)
  - **Đầu ra:** `.github/workflows/ci.yml` chạy với PostgreSQL 16 service và Mock Adapters; `TrustPay-Infrastructure/` (`compose.local.yml`, `compose.demo.yml`, `Caddyfile`, `.env.example`, `init/001-roles.sql`); `TrustPay-Arena/` tách riêng (`compose.arena.yml`, `exporter/validate_report.py`).
  - **Điều kiện xong:** `validate_report.py` + kiểm tra cách ly (`ISOLATION_OK`) xác nhận không kéo Arena/Shield OFF vào protected app/compose.

### C. Luồng B — Frontend, Agent/Speech Core & Evaluation Dataset

- [x] **M1-04 · Bootstrap `TrustPay-Frontend/` (Shadcn Fintech) & App Shell — B.** [Chi tiết M1-04](M1-04.md)
  - **Đầu ra:** Nhập từ `abderrahimghazali/shadcn-fintech` (`a905058c75a840896d27a16991f2e7cc1ca06f3f`), kiểm script sạch, ghi MIT + SHA vào `THIRD_PARTY_NOTICES.md`, sinh `pnpm-lock.yaml`, bỏ Clerk/crypto/investments/cards/budgets, dựng App Shell tiếng Việt (Desktop 3 cột + Mobile bottom nav), tokens mục 08, `DemoNotice`, proxy `/api/v1/*` và `src/lib/api/client.ts`.
  - **Điều kiện xong:** `pnpm install --frozen-lockfile`, `eslint .`, `tsc --noEmit`, `pnpm build` đạt 0 lỗi; không có `frontend/` dư thừa.

- [x] **M1-05 · Di chuyển lõi Agent & Speech (Mock) vào `TrustPay-Backend/app/` — B.** [Chi tiết M1-05](M1-05.md)
  - **Đầu ra:** `app/modules/agent/` (`schemas.py` `p0-agent-intent-v1` + `p0-cart-plan-v1`, `ports.py`, `prompts.py` kèm SHA-256, `providers/mock.py`), `app/modules/agentshield/` (`ports.py` 8-tool allowlist, `guardian.py`), `app/modules/speech/` (`media.py` async EBML/`ffprobe`, `ssml.py`, `ports.py`, `providers/mock.py`).
  - **Điều kiện xong:** `tests/unit/` (8/8) pass 100% không gọi mạng (dùng `ffmpeg`/`ffprobe` thật trên fixture sinh cục bộ).

- [x] **M1-06 · Dựng khung UI các màn hình chính theo Mock Contract — B.** [Chi tiết M1-06](M1-06.md)
  - **Đầu ra:** Đủ 10 route Next.js build sạch: `/`, `/dashboard`, `/assistant` (chat, voice push-to-talk + `voiceRevision`, `contactOptions`, `TrustedDraftCard`, `DemoPinDialog`, recovery `PENDING`/`UNKNOWN`), `/transactions`, `/transactions/[id]`, `/security`, `/arena`, `/evaluation` (chỉ đọc `/arena-report.v1.json`, thiếu hiện **Chưa có dữ liệu**).
  - **Điều kiện xong:** Typecheck & build pass 100%, không optimistic debit, không nút chạy Arena online.

### D. Khóa tài nguyên, tập đánh giá và Cổng ra mốc M1

- [x] **M1-08 · Khởi tạo `TrustPay-Datasets/`, xác nhận quyền vận hành & Chốt Gate M1 — Cả nhóm.** [Chi tiết M1-08](M1-08.md)
  - **Đầu ra:** `TrustPay-Datasets/` khóa SHA-256 (`ai-vietnamese-eval.v1.json` 20+10, `voice-eval-catalog.v1.json` 15 clips, `arena-fixtures.v1.json` 30+10); cập nhật xác nhận nhân sự/nhà cung cấp/hạ tầng trong tài liệu `05`, `06`, `09`, `15`; đạt 4/4 tiêu chí ra mốc M1.
  - **Điều kiện xong:** Đạt toàn bộ 4 tiêu chí ra mốc M1; chốt **Go sang M2 (26/11/2026)** kèm ghi nhận hạn gỡ vướng AWS/DNS trước smoke HTTPS M2.

---

## 3. Điều kiện ra mốc M1 (Exit Criteria)

**Kết luận Gate M1:** **M1 — Passed (4/4 tiêu chí đạt ngày 25/11/2026 UTC+7).**

| # | Tiêu chí ra mốc M1 | Cách kiểm chứng | Trạng thái |
|---|---|---|---|
| 1 | Contract & DTO `turn / draft / confirm / lookup / voice` được A và B duyệt chung | `TrustPay-Contracts/public-openapi.yaml` (`0245dc4c...35e8af2`) + 7 JSON schemas + 9 examples (`pytest tests/contract/` 3/3 pass) | **Đạt** |
| 2 | DB PostgreSQL 16 mới migrate từ rỗng và seed hai phiên độc lập thành công | `alembic upgrade head` (`0001_m1_foundations`) trên PG 16.11 + `pytest tests/integration/test_m1_session_pg.py` (`VT-01` pass) | **Đạt** |
| 3 | Frontend dựng từ Shadcn Fintech build sạch và đọc mock đúng kiểu hợp đồng | `pnpm install --frozen-lockfile`, `eslint .`, `tsc --noEmit`, `pnpm build` (10 routes, 0 lỗi) + `THIRD_PARTY_NOTICES.md` | **Đạt** |
| 4 | CI chạy kiểm tất định không cần key live; chốt được quyền/ngân sách tài nguyên trọng yếu | Backend `ruff`/`mypy`/`pytest` 14/14 pass, `ISOLATION_OK`, bảng xác nhận tài nguyên trong [M1-08](M1-08.md) & mục `05`/`06`/`09`/`15` | **Đạt** |

---

## 4. Kết quả thực hiện trong ngày

- `M1-01` · **Đã làm** · Hoàn thiện `TrustPay-Contracts/public-openapi.yaml` (17 route), 7 JSON Schema 2020-12 và 9 ví dụ DTO · `tests/contract/test_contracts.py` (2/2 pass).
- `M1-02` · **Đã làm** · Scaffold `TrustPay-Backend/`, chốt `uv.lock`, middleware CSRF/Origin/RequestId, `/healthz`, `/readyz` · `ruff`, `mypy` (61 files), `tests/architecture/` (2/2 pass).
- `M1-03` · **Đã làm** · Alembic `0001_m1_foundations`, role `trustpay_migrator`/`trustpay_runtime`, seed độc lập, 4 route M1 · `tests/integration/test_m1_session_pg.py` trên PG 16.11 (pass).
- `M1-04` · **Đã làm** · Nhập `abderrahimghazali/shadcn-fintech` (`a905058c`), bỏ Clerk/trang thừa, dựng App Shell tiếng Việt & API client · `THIRD_PARTY_NOTICES.md`, `pnpm-lock.yaml`, `pnpm build` 0 lỗi.
- `M1-05` · **Đã làm** · Di chuyển strict schemas (`p0-agent-intent-v1`, `p0-cart-plan-v1`), Privacy Guardian, async `measure_webm_opus`, SSML escaping và Mock Adapters · `tests/unit/` (8/8 pass).
- `M1-06` · **Đã làm** · Dựng đủ 10 route UI theo contract mock (`/`, `/dashboard`, `/assistant`, `/transactions`, `/transactions/[id]`, `/security`, `/arena`, `/evaluation`) · `eslint .`, `tsc --noEmit`, `next build` pass.
- `M1-07` · **Đã làm** · Tạo `.github/workflows/ci.yml`, `TrustPay-Infrastructure/` và `TrustPay-Arena/` tách biệt · `validate_report.py` & `ISOLATION_OK`.
- `M1-08` · **Đã làm** · Khóa `TrustPay-Datasets/` (20+10 AI, 15 voice, 30+10 Arena), cập nhật quyết định tài nguyên/nhân sự vào mục `05`/`06`/`09`/`15` · `test_datasets.py` pass, Gate M1 **4/4 Đạt**.
- **M1-08 · Đã cấp stack AWS và kiểm SSM.** Billing xác nhận Free plan với 100 USD credit khả dụng trước khi cấp. CloudFormation `trustpay-demo` đạt `CREATE_COMPLETE` tại Singapore, EC2 `c7i-flex.large` đang chạy và `whoami` qua Session Manager trả về `ssm-user`. Ổ data đã mount theo UUID, Docker đang `active`, Compose `v5.8.0` và kiểm UUID trước khi Docker khởi động trả `status=0`. Người vận hành xác nhận bản ghi A của hostname tạm `trustpay.duckdns.org` trả về Elastic IP. Smoke HTTPS M2 còn cần image ứng dụng và kiểm quyền GHCR pull. [Hướng dẫn AWS](../../../TrustPay-Infrastructure/aws/README.md).

---

## 5. Vướng mắc, rủi ro cần gỡ sớm trong Day 2

| Hạng mục | Tác động nếu trễ | Người xử lý | Hành động gỡ vướng |
|---|---|---|---|
| **Quyền GHCR pull, image digest & mở ingress cho AWS EC2** | Stack AWS nền (`c7i-flex.large`, `trustpay.duckdns.org`) đã sẵn sàng, nhưng thiếu GHCR pull/digest và `WebIngress=enabled` sẽ chặn smoke HTTPS M2 (26/11) | A | Đã chuẩn bị xong cầu nối deploy (`Dockerfile`, `/run/secrets`, `release-images.yml`, scripts EC2); đầu M2 publish digest GHCR, khởi tạo secrets/roles trên EC2 và chạy `smoke-https.sh`. |
| **Quota & `thinkingConfig` của `gemini-4-hydrogen`** | M0-04 từng ghi nhận timeout 15s ở STT `thinkingLevel: LOW`; cần chuẩn bị sớm để không nghẽn M4/M6 | B | Xác nhận tier/quota Google Gemini ở `M1-08`; lên lịch chạy **Live Gate §12.7.3 (LLM) & §13.5.1 (STT)** sớm nhất có thể (chậm nhất M4), giữ `gemini-3.5-flash-lite` làm mốc đối chứng. |
| **Supply chain & loại bỏ Clerk ở Shadcn Fintech** | Nếu kéo nhầm bản clone không chính thức hoặc sót code Clerk sẽ gây lỗi build/bảo mật | B | Chỉ lấy từ `github.com/abderrahimghazali/shadcn-fintech`, kiểm `package.json`/scripts trước `pnpm install` (`M1-04`). |
| **Ranh giới `agent` và `CONVERSATION_BUSY`** | Dễ vô tình giữ DB lock khi gọi LLM hoặc import nhầm service ghi sổ | A + B | Bật `tests/architecture/` ngay từ `M1-02` và dùng cột lease `active_turn_id` trên `conversations` ở `M1-03`. |

---

## 6. Bàn giao sang Day 3 — M2 (Protected Transfer · 26/11/2026)

- [ ] **Ghép lát cắt dọc Chuyển tiền có bảo vệ qua HTTP thật (A + B):** Chat/Mock Agent → `find_contacts` → `propose_draft` → `GET /drafts/{id}` → Trusted Draft Card → `POST /drafts/{id}/confirm` (Demo PIN + `Idempotency-Key` + AgentShield cơ bản) → Receipt nguyên tử trên PostgreSQL 16 (`VT-02`, `VT-03`).
- [ ] **Triển khai smoke HTTPS sớm trên AWS EC2 + Caddy (A):** Kiểm TLS, cookie `__Host-trustpay_sid`, CSRF cùng origin và chặn route nội bộ (`/readyz`, docs, Arena). Chưa mở đường ghi công khai nếu cổng an toàn chưa đủ.
- [ ] **Chuẩn bị E2E Playwright đầu tiên trên stack Compose (B):** Kịch bản `E2E-01` (Start demo) và `E2E-02` (Text transfer — không debit trước confirm).

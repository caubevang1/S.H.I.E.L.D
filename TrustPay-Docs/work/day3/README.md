# Day 3 — Chuyển tiền có bảo vệ (M2 — Protected Transfer)

**Ngày:** 26/11/2026 (UTC+7) · **Mốc kế hoạch:** M2 — Protected transfer  
**Trạng thái:** **M2 Local Code & E2E Passed (3/4 tiêu chí cục bộ đạt · Chờ Operator chạy GHCR + EC2 rollout cho M2-06 Smoke HTTPS)** — đã hoàn tất `M2-01`–`M2-05` trên PostgreSQL 16.11 và Next.js live (`NEXT_PUBLIC_MOCK_API=false`); cấu hình `M2-06` (`0002_m2_protected_transfer`, `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=false`) đã sẵn sàng.

[Hướng dẫn nhật ký công việc](../README.md) · [Nhật ký Day 2 (M1)](../day2/README.md) · [Danh mục TrustPay Docs](../../README.md) · [Master Timeline](../../14.%20Master%20timelines.md) · [Staffing Plan](../../15.%20Resource%20%26%20Staffing%20Plan.md) · [Deployment Infrastructure](../../09.%20Deployment%20infrastructure.md)

---

## 1. Trạng thái sẵn sàng trước khi mở code M2

- **M1 Passed (4/4):** Contract OpenAPI 3.1 (17 routes) + JSON Schema 2020-12, FastAPI Modular Monolith, PostgreSQL 16.11 (`0001_m1_foundations`), Next.js 16 Shadcn Fintech (10 routes), lõi Agent/AgentShield/Speech mock và `TrustPay-Datasets/` đã khóa SHA-256.
- **Nền AWS & Deploy Bridge đã sẵn sàng:**
  - CloudFormation `trustpay-demo` (`c7i-flex.large`, Singapore, `WebIngress=disabled`) `CREATE_COMPLETE`; SSM (`ssm-user`), mount EBS UUID (`/srv/trustpay/data`), Docker Compose `v5.8.0`, chặn IPv4 IMDSv2 từ container (`DOCKER-USER`) và DNS `trustpay.duckdns.org` → EIP đã kiểm.
  - Đã có `TrustPay-Backend/Dockerfile`, `TrustPay-Frontend/Dockerfile` (`output: "standalone"`), đọc `/run/secrets/*` trong `config.py` và `alembic/env.py`, workflow `.github/workflows/release-images.yml` (GHCR `linux/amd64`), cùng các script `preflight-ec2.sh`, `bootstrap-db-roles.sh`, `smoke-https.sh` trong `TrustPay-Infrastructure/scripts/`.
  - **Ràng buộc giữ an toàn:** `TRUSTPAY_PROVIDER_MODE=mock` cho suốt M2; chỉ mở `WebIngress=enabled` sau khi kiểm nội bộ và giữ đường ghi công khai đúng phạm vi an toàn của M2/M3.

---

## 2. Mục tiêu và Checklist Day 3 — M2

Bám [Master Timeline §14.2](../../14.%20Master%20timelines.md) và [Staffing Plan §15.3](../../15.%20Resource%20%26%20Staffing%20Plan.md). **Ưu tiên thứ nhất (đường găng):** ghép lát cắt dọc chuyển tiền giả lập từ yêu cầu tiếng Việt đến receipt nguyên tử trên PostgreSQL 16 và kiểm smoke HTTPS sớm trên EC2.

- [x] **M2-01 · Alembic `0002_m2_protected_transfer` & Ràng buộc sổ cái — A.** [Chi tiết M2-01](M2-01.md)
  - **Đầu ra:** Migration `0002_m2_protected_transfer` tạo bảng `transaction_drafts`, `draft_versions`, `confirmation_requests`, `mandates`, `transactions`, `ledger_entries`, `receipts` (đồng bộ tên bảng Doc 04 §2.2), constraint trigger DB-05 (`check_complete_transaction`) và phân quyền tối thiểu cho `trustpay_runtime` (chỉ DML được phép, không `UPDATE`/`DELETE` trên `draft_versions`, `transactions`, `ledger_entries`, `receipts`, `security_events`, `messages`).
  - **Điều kiện xong:** `alembic upgrade head` chạy sạch trên PostgreSQL 16.11 từ `0001_m1_foundations`; `test_m2_01_runtime_role_immutability_and_db05_trigger` pass.

- [x] **M2-02 · Conversation Service, LangGraph Branch A (`TRANSFER` / `QUERY`), `ToolGateway` & Draft Edit/Cancel — A + B.** [Chi tiết M2-02](M2-02.md)
  - **Đầu ra:** Service quản lý hội thoại (`POST /api/v1/conversations`, `POST /api/v1/conversations/{id}/messages`), đọc/sửa/hủy draft (`GET /api/v1/drafts/{id}`, `PATCH /api/v1/drafts/{id}`, `POST /api/v1/drafts/{id}/cancel` cho `TRANSFER` để nối trọn nút Sửa/Hủy trên UI `/assistant`) với lease `CONVERSATION_BUSY`, Hybrid Guarded LangGraph nhánh `TRANSFER`/`QUERY` dùng Mock Adapter và 8-tool `ToolGateway` (`find_contacts`, `propose_draft`, ...), làm rõ tên trùng (`Minh`) và tiền mơ hồ trước khi dựng draft bất biến.
  - **Điều kiện xong:** Architecture test import boundary (`2/2`) pass 100%; unit tests (`tests/unit/`) pass; gửi turn tạo draft thành công nhưng ví chưa bị trừ tiền.

- [x] **M2-03 · Confirm Engine (T1/T2/T3), Mandate HMAC-SHA256, AgentShield cơ bản & Lookup/Receipt — A.** [Chi tiết M2-03](M2-03.md)
  - **Đầu ra:** Xác thực Demo PIN (`argon2-cffi`, giới hạn 5 lần/15 phút/phiên), đăng ký T1 (`Idempotency-Key`), cấp Mandate HMAC-SHA256 TTL 120s, kiểm cuối AgentShield thuần Python, commit T2 (`READ COMMITTED`, khóa theo thứ tự ID tăng dần, ghi double-entry + receipt + audit cùng transaction), chốt T3 khi fail; cổng `TRUSTPAY_PUBLIC_CONFIRM_ENABLED` (mặc định `true` ở local/CI, `false` trên EC2 trước Gate M3 → `503 API_UNAVAILABLE`); hoàn thiện `POST /api/v1/drafts/{id}/confirm`, `GET /api/v1/confirmations/status`, `GET /api/v1/transactions`, `GET /api/v1/transactions/{id}`, `GET /api/v1/security/events`.
  - **Điều kiện xong:** `ruff check`, `mypy` (80 files) và `pytest` (`24/24`, gồm `VT-01`, `VT-02`, `VT-03` trên PG 16.11) pass 100%.

- [x] **M2-04 · Nối Frontend Live API (`NEXT_PUBLIC_MOCK_API=false`) cho Luồng Chuyển tiền — B.** [Chi tiết M2-04](M2-04.md)
  - **Đầu ra:** Màn hình `/assistant`, `/dashboard`, `/transactions`, `/transactions/[id]`, `/security` đọc/ghi API thật qua same-origin `/api/v1/*`: Start/Reset demo, chọn danh bạ khi trùng tên, hiển thị `TrustedDraftCard` (snapshot + version + TTL), `DemoPinDialog` (không lưu PIN vào query cache), receipt sau commit và danh sách lịch sử/security events.
  - **Điều kiện xong:** `pnpm install --frozen-lockfile`, `eslint .`, `tsc --noEmit`, `NEXT_PUBLIC_MOCK_API=false pnpm build` (10 routes) đạt 0 lỗi; không optimistic debit trên UI.

- [x] **M2-05 · Playwright E2E Baseline (`E2E-01`, `E2E-02`) — B.** [Chi tiết M2-05](M2-05.md)
  - **Đầu ra:** Bộ test Playwright (`TrustPay-Frontend/e2e/m2-protected-transfer.spec.ts`) chạy trên stack thật (`NEXT_PUBLIC_MOCK_API=false` + FastAPI + PG 16.11 + Mock Provider): `E2E-01` (Start demo → kiểm ví 10.000.000 VND + Reset thu hồi phiên) và `E2E-02` (Chat chuyển tiền → chọn `Minh` → xác nhận chưa debit trước confirm → nhập PIN → nhận 1 receipt & số dư giảm còn `9.800.000 đ`).
  - **Điều kiện xong:** `E2E-01` và `E2E-02` pass `2/2` (`2.3s`).

- [ ] **M2-06 · Publish GHCR Images & Smoke HTTPS sớm trên AWS EC2 (`trustpay.duckdns.org`) — A.** [Chi tiết M2-06](M2-06.md)
  - **Đầu ra:** Chạy `.github/workflows/release-images.yml` (`publish=true`) lấy `@sha256:` digests; trên EC2 chạy `preflight-ec2.sh`, `bootstrap-db-roles.sh`, pull theo digest với PAT `read:packages`, chạy `migrate`, nâng `TRUSTPAY_EXPECTED_ALEMBIC_REVISION=0002_m2_protected_transfer` (giữ `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=false`), bật stack và mở `WebIngress=enabled`; chạy `smoke-https.sh trustpay.duckdns.org`.
  - **Điều kiện xong:** TLS hợp lệ, cookie `__Host-trustpay_sid` + CSRF + 404 route nội bộ (`/readyz`, `/docs`, `/arena/runs`) pass từ mạng ngoài; confirm công khai trả `503 API_UNAVAILABLE` cho tới khi qua Gate M3. *(Cấu hình Compose/`.env.example`/smoke script đã cập nhật sẵn sàng; chờ operator rollout GHCR/EC2.)*

---

## 3. Điều kiện ra mốc M2 (Exit Criteria)

| # | Tiêu chí ra mốc M2 | Cách kiểm chứng | Trạng thái |
|---|---|---|---|
| 1 | Một giao dịch chuyển tiền hợp lệ qua HTTP/PostgreSQL tạo đúng 1 receipt, debit = credit | `pytest` integration `VT-02` + `E2E-02` trên PostgreSQL 16 thật | **Đạt** (`pytest` 24/24 + `E2E-02` pass) |
| 2 | Không debit trước confirm và không ghi nếu thiếu quyền/sai PIN/sai version | `pytest` integration `VT-03` kiểm số dư & bảng `ledger_entries` sau từ chối | **Đạt** (`VT-03` + DB-05 trigger pass) |
| 3 | Frontend nối live API (`NEXT_PUBLIC_MOCK_API=false`) chạy được `E2E-01` & `E2E-02` | Playwright E2E log + kiểm tra zero optimistic debit | **Đạt** (`E2E-01` & `E2E-02` 2/2 pass) |
| 4 | Smoke HTTPS sớm trên EC2 (`trustpay.duckdns.org`) qua cổng bảo mật cơ bản | `smoke-https.sh` pass (`200 /healthz`, 404 internal/Arena, 403 CSRF, `__Host-` cookie) | Chưa chạy (chờ operator rollout GHCR/EC2) |

---

## 4. Bàn giao dự kiến sang Day 4 — M3 (AgentShield Hardening · 27/11/2026)

- Hoàn thiện hardening Mandate/Snapshot binding, concurrent lock tests (`VT-05`, `VT-06`, `VT-07`), idempotency conflict (`409`), crash/timeout T1/T2/T3 reconciliation (`VT-09`..`VT-12`) và UI read-only recovery (`PENDING` / `UNKNOWN` poll `1s -> 2s -> 4s`, không tự retry `POST /confirm`).

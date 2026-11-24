# Day 3 — Chuyển tiền có bảo vệ (M2 — Protected Transfer)

**Ngày:** 26/11/2026 (UTC+7) · **Mốc kế hoạch:** M2 — Protected transfer  
**Trạng thái:** **Ready to execute** (đã qua Gate M1 4/4; đã dựng nền AWS `trustpay-demo` (`c7i-flex.large`, `ap-southeast-1`, `trustpay.duckdns.org`) và chuẩn bị đầy đủ cầu nối triển khai `Repo → GHCR → EC2`).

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

- [ ] **M2-01 · Alembic `0002_m2_protected_transfer` & Ràng buộc sổ cái — A.**
  - **Đầu ra:** Migration `0002_m2_protected_transfer` tạo bảng `drafts`, `draft_versions`, `confirmations`, `mandates`, `transactions`, `ledger_entries`, `receipts`, constraint trigger DB-05 (kiểm cân bằng debit = credit, số dư không âm lúc commit) và phân quyền tối thiểu cho `trustpay_runtime` (chỉ DML được phép, không `UPDATE`/`DELETE` trên ledger/receipt/audit).
  - **Điều kiện xong:** `alembic upgrade head` chạy sạch trên PostgreSQL 16 từ `0001_m1_foundations`; test integration chứng minh role runtime không thể sửa/xóa ledger hay receipt.

- [ ] **M2-02 · Conversation Service, LangGraph Branch A (`TRANSFER` / `QUERY`) & `ToolGateway` — A + B.**
  - **Đầu ra:** Service quản lý hội thoại (`POST /api/v1/conversations`, `POST /api/v1/conversations/{id}/messages`, `GET /api/v1/drafts/{id}`) với lease `CONVERSATION_BUSY`, Hybrid Guarded LangGraph nhánh `TRANSFER`/`QUERY` dùng Mock Adapter và 8-tool `ToolGateway` (`find_contacts`, `propose_draft`), làm rõ tên trùng (`Minh`) và tiền mơ hồ trước khi dựng draft bất biến.
  - **Điều kiện xong:** Architecture test import boundary tiếp tục pass 100%; gửi turn tạo draft thành công nhưng ví chưa bị trừ tiền.

- [ ] **M2-03 · Confirm Engine (T1/T2/T3), Mandate HMAC-SHA256, AgentShield cơ bản & Lookup/Receipt — A.**
  - **Đầu ra:** Xác thực Demo PIN (`argon2-cffi`, giới hạn 5 lần/15 phút/phiên), đăng ký T1 (`Idempotency-Key`), cấp Mandate HMAC-SHA256 TTL 120s, kiểm cuối AgentShield thuần Python, commit T2 (`READ COMMITTED`, khóa theo thứ tự ID tăng dần, ghi double-entry + receipt + audit cùng transaction), chốt T3 khi fail; hoàn thiện `POST /api/v1/drafts/{id}/confirm`, `GET /api/v1/confirmations/status`, `GET /api/v1/transactions`, `GET /api/v1/transactions/{id}`, `GET /api/v1/security/events`.
  - **Điều kiện xong:** Integration tests PostgreSQL 16 (`VT-02`, `VT-03`) chứng minh: 1 confirm hợp lệ sinh đúng 1 receipt và cân bằng debit/credit; PIN sai / hết hạn / snapshot sai / thiếu confirm bị AgentShield chặn, không debit.

- [ ] **M2-04 · Nối Frontend Live API (`NEXT_PUBLIC_MOCK_API=false`) cho Luồng Chuyển tiền — B.**
  - **Đầu ra:** Màn hình `/assistant`, `/dashboard`, `/transactions`, `/transactions/[id]`, `/security` đọc/ghi API thật qua same-origin `/api/v1/*`: Start/Reset demo, chọn danh bạ khi trùng tên, hiển thị `TrustedDraftCard` (snapshot + version + TTL), `DemoPinDialog` (không lưu PIN vào query cache), receipt sau commit và danh sách lịch sử/security events.
  - **Điều kiện xong:** `eslint .`, `tsc --noEmit`, `pnpm build` (chế độ `NEXT_PUBLIC_MOCK_API=false`) đạt 0 lỗi; không optimistic debit trên UI.

- [ ] **M2-05 · Playwright E2E Baseline (`E2E-01`, `E2E-02`) — B.**
  - **Đầu ra:** Bộ test Playwright chạy trên stack thật (`NEXT_PUBLIC_MOCK_API=false` + Mock Provider): `E2E-01` (Start demo → kiểm ví 10.000.000 VND + Reset thu hồi phiên) và `E2E-02` (Chat chuyển tiền → chọn `Minh` → xác nhận chưa debit trước confirm → nhập PIN → nhận 1 receipt & số dư giảm đúng).
  - **Điều kiện xong:** `E2E-01` và `E2E-02` pass ổn định trên local/CI.

- [ ] **M2-06 · Publish GHCR Images & Smoke HTTPS sớm trên AWS EC2 (`trustpay.duckdns.org`) — A.**
  - **Đầu ra:** Chạy `.github/workflows/release-images.yml` (`publish=true`) lấy `@sha256:` digests; trên EC2 chạy `preflight-ec2.sh`, `bootstrap-db-roles.sh`, pull theo digest với PAT `read:packages`, chạy `migrate`, nâng `TRUSTPAY_EXPECTED_ALEMBIC_REVISION=0002_m2_protected_transfer`, bật stack và mở `WebIngress=enabled`; chạy `smoke-https.sh trustpay.duckdns.org`.
  - **Điều kiện xong:** TLS hợp lệ, cookie `__Host-trustpay_sid` + CSRF + 404 route nội bộ (`/readyz`, `/docs`, `/arena/runs`) pass từ mạng ngoài. Nếu cổng an toàn confirm chưa hoàn tất M2/M3 thì giữ confirm ở trạng thái giới hạn kiểm nội bộ theo Timeline §14.2.

---

## 3. Điều kiện ra mốc M2 (Exit Criteria)

| # | Tiêu chí ra mốc M2 | Cách kiểm chứng | Trạng thái |
|---|---|---|---|
| 1 | Một giao dịch chuyển tiền hợp lệ qua HTTP/PostgreSQL tạo đúng 1 receipt, debit = credit | `pytest` integration `VT-02` + `E2E-02` trên PostgreSQL 16 thật | Chưa chạy |
| 2 | Không debit trước confirm và không ghi nếu thiếu quyền/sai PIN/sai version | `pytest` integration `VT-03` kiểm số dư & bảng `ledger_entries` sau từ chối | Chưa chạy |
| 3 | Frontend nối live API (`NEXT_PUBLIC_MOCK_API=false`) chạy được `E2E-01` & `E2E-02` | Playwright E2E log + kiểm tra zero optimistic debit | Chưa chạy |
| 4 | Smoke HTTPS sớm trên EC2 (`trustpay.duckdns.org`) qua cổng bảo mật cơ bản | `smoke-https.sh` pass (`200 /healthz`, 404 internal/Arena, 403 CSRF, `__Host-` cookie) | Chưa chạy |

---

## 4. Bàn giao dự kiến sang Day 4 — M3 (AgentShield Hardening · 27/11/2026)

- Hoàn thiện hardening Mandate/Snapshot binding, concurrent lock tests (`VT-05`, `VT-06`, `VT-07`), idempotency conflict (`409`), crash/timeout T1/T2/T3 reconciliation (`VT-09`..`VT-12`) và UI read-only recovery (`PENDING` / `UNKNOWN` poll `1s -> 2s -> 4s`, không tự retry `POST /confirm`).

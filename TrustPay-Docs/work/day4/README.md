# Day 4 — Củng cố bảo mật & Bất biến sổ cái (M3 — AgentShield)

**Ngày:** 27/11/2026 (UTC+7) · **Mốc kế hoạch:** M3 — AgentShield  
**Trạng thái:** **M3 — Passed (5/5 tiêu chí Gate M3 đạt 100%, 0 vi phạm tài chính/bảo mật; EC2 `trustpay.duckdns.org` pass `smoke-https.sh --verify-confirm` 18/18 checks với `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true`, `mock`).**

[Hướng dẫn nhật ký công việc](../README.md) · [Nhật ký Day 3 (M2)](../day3/README.md) · [Danh mục TrustPay Docs](../../README.md) · [Master Timeline](../../14.%20Master%20timelines.md) · [Staffing Plan](../../15.%20Resource%20%26%20Staffing%20Plan.md) · [Database Design](../../04.%20Database%20design%20%26%20analysis.md) · [API Contracts](../../07.%20API%20contracts.md) · [Security Design](../../10.%20Security%20Design%20%26%20Threat%20Model.md) · [Testing & Evaluation](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

---

## 1. Trạng thái sẵn sàng trước khi mở code M3

- **M2 — Passed (4/4 tiêu chí, Go sang M3):**
  - **Backend & DB:** Alembic `0002_m2_protected_transfer` đã chạy sạch trên PostgreSQL 16.11 cùng deferred trigger DB-05 (`check_complete_transaction`) và phân quyền tối thiểu `trustpay_runtime`. Confirm Engine (T1/T2/T3), Mandate HMAC-SHA256 TTL 120s, `ToolGateway` 8 tool, LangGraph Nhánh A (`TRANSFER`/`QUERY`), và các route draft/confirm/lookup/history/security đều hoạt động (`ruff`, `mypy --strict` 80 files, `pytest` 24/24 pass).
  - **Frontend & E2E:** Next.js 16 đã nối live API (`NEXT_PUBLIC_MOCK_API=false`) qua same-origin `/api/v1/*`, đạt `eslint .`, `tsc --noEmit`, `pnpm build` và Playwright baseline `E2E-01`/`E2E-02` (2/2 pass, 0 optimistic debit).
  - **AWS EC2 (`https://trustpay.duckdns.org`):** Đã publish GHCR digests M2, cấp TLS Let's Encrypt qua Caddy và vượt qua `smoke-https.sh` (14/14 checks). Hiện đang giữ **`TRUSTPAY_PUBLIC_CONFIRM_ENABLED=false`** (`503 API_UNAVAILABLE`) và **`TRUSTPAY_PROVIDER_MODE=mock`** chờ qua Gate M3.
- **Các khoảng trống cần đóng dứt điểm trong Day 4 (đối chiếu code M2 với tài liệu `04`/`07`/`08`/`10`/`11`):**
  - Chưa có tác vụ đối soát vận hành nội bộ chốt các bản ghi `PENDING` bị kẹt sau crash T1 khi quá TTL mandate 120s (Doc 04 §4.3, Doc 09 §09.8).
  - Một số nhánh lỗi biên ở `confirm_service.py`, `draft_service.py` và `identity/service.py` cần chuẩn hóa: đồng bộ `error.code == error.confirmation.reasonCode`, bắt lỗi DB ở T3 về `503 CONFIRMATION_OUTCOME_UNAVAILABLE`, kiểm tường minh 0 `transactions` trước khi chốt T3, chuẩn hóa đồng hồ `db_clock(db)` và thứ tự khóa §4.1 trong `reset_session`.
  - Chưa có bộ kiểm thử tích hợp PostgreSQL 16 đầy đủ cho `VT-05`, `VT-06`, `VT-07` (cạnh tranh dùng barrier 2 kết nối thật + rollback giữa 2 bút toán + lock-wait TTL), `VT-09` (crash T1/T2/T3, conflict 409), `VT-10`, `VT-11` (canary redaction), `VT-12` (zero DB lock khi inference).
  - Frontend `assistant/page.tsx` cần bổ sung `AbortController`/dừng polling khi unmount hoặc gặp `401 AUTH_REQUIRED`, chống bấm chồng **Kiểm tra lại**, xử lý `401` toàn cục trên `client.ts`, hoàn thiện đổi `contactId`/hiển thị lỗi trong Edit/Cancel dialog, bộ lọc + phân trang `/security`, và mở rộng Playwright `E2E-04`–`E2E-09`.
- **Phạm vi & phân bổ giờ theo [Staffing Plan §15.3](../../15.%20Resource%20%26%20Staffing%20Plan.md):** Kế hoạch **5 giờ A + 4 giờ B + 3 giờ dự phòng nhóm**. Toàn bộ M3 giữ phạm vi đường ghi cốt lõi `TRANSFER` và chạy **Mock Provider**; chưa làm `PAY_BILL`/`CINEMA_CHECKOUT` (`VT-08`), Voice live (`VT-04`) hay Live Gate `gemini-4-hydrogen` (thuộc Day 5 / M4).

---

## 2. Mục tiêu và Checklist Day 4 — M3

Bám [Master Timeline §14.2](../../14.%20Master%20timelines.md), [Database Design §3–§4](../../04.%20Database%20design%20%26%20analysis.md), [API Contracts §6](../../07.%20API%20contracts.md), [Security Design §10.6–§10.8](../../10.%20Security%20Design%20%26%20Threat%20Model.md) và [Testing Strategy §11.3–§11.4](../../11.%20Testing%20%26%20Evaluation%20Strategy.md).

**Thứ tự triển khai (song song A & B, hợp nhất tại cổng M3-07):** **A** hoàn thiện hardening backend + tác vụ đối soát (`M3-01`) trước rồi chạy loạt suite PostgreSQL 16 (`M3-02 → M3-03`); song song **B** harden UI recovery/edit/cancel/security (`M3-05`). Khi `M3-01` và `M3-05` xanh, cả hai chạy `M3-04` (audit canary + boundary) và `M3-06` (`E2E-04`–`E2E-09`). Cuối ngày, **chỉ sau khi đạt 100% Gate M3 (0 vi phạm tài chính/bảo mật)**, A và B thực hiện `M3-07` để mở `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true` trên EC2.

### A. Luồng A — Backend Hardening, Concurrency, T1/T2/T3 & Financial Oracle

- [x] **M3-01 · Hardening Confirm Engine (T1/T2/T3), Lock Order, Error Contract & Reconciliation Job — A.** [Chi tiết M3-01](M3-01.md)
  - **Đầu ra:**
    - `app/modules/transaction/confirm_service.py`: bảo đảm `error.code == error.confirmation.reasonCode` trên mọi kết quả terminal (`CANCELLED` → `CONFIRMATION_CANCELLED`, xử lý đúng `AUTH_REQUIRED` giữa T1–T2, fail-closed `503 SECURITY_CHECK_UNAVAILABLE` khi policy trả `REVIEW` hoặc không xác minh được); bắt `SQLAlchemyError` tại T3 trả `503 CONFIRMATION_OUTCOME_UNAVAILABLE` (không kèm `error.confirmation` giả); trong `_finalize_t3_failure`, kiểm tra tường minh dưới lock cả `req.status == "PENDING"` lẫn chưa tồn tại bản ghi `transactions` cho `request_id` trước khi chốt không thành công.
    - `app/modules/identity/service.py` & `app/modules/transaction/draft_service.py`: dùng thống nhất `db_clock(db)` (`SELECT clock_timestamp()`) cho kiểm tra hạn phiên; tuân đúng thứ tự khóa §4.1 (`demo_sessions → transaction_drafts → confirmation_requests → mandates`) trong `reset_session` và ghi `SecurityEvent` cho các `PENDING` bị thu hồi; trong `PATCH /drafts/{id}`, trả `404 RESOURCE_NOT_FOUND` nếu `contactId` không tồn tại hoặc thuộc phiên khác (chỉ trả `403 PAYEE_NOT_ALLOWED` khi contact cùng phiên không hợp lệ).
    - `app/modules/transaction/reconciliation.py` (CLI nội bộ `python -m app.modules.transaction.reconciliation`, **tuyệt đối không gắn HTTP public route hay GET**): chỉ chốt các `confirmation_requests(PENDING)` đã quá hạn mandate 120s sau khi khóa theo §4.1 (dùng `SKIP LOCKED`/lock timeout có giới hạn để không cản T2 đang chạy), xác minh `mandate.expires_at <= clock_timestamp()` và 0 bản ghi `transactions` → chốt `EXPIRED / MANDATE_EXPIRED` + audit đã lọc; **không bao giờ tự thực thi lại T2**.
  - **Điều kiện xong:** `ruff check`, `mypy --strict`, `tests/unit/` và `tests/contract/` pass 100%; không có đường GET nào gây thay đổi trạng thái DB.

- [x] **M3-02 · Bộ kiểm thử PostgreSQL 16: Ownership, Bounds, Mandate/Snapshot & TTL (`VT-01`, `VT-05`, `VT-06`) — A.** [Chi tiết M3-02](M3-02.md)
  - **Đầu ra:** Suite integration trên PostgreSQL 16 thật (có đồng hồ server điều khiển được trong test, **không dùng `sleep`**) với ID ca ổn định:
    - `VT-01/*` (Hardening BOLA & Lifecycle): 2 phiên A/B kiểm chéo toàn bộ endpoint (`GET/PATCH /drafts/{id}`, `POST /cancel`, `POST /confirm`, `GET /confirmations/status`, `GET /transactions/{id}`, cursor `GET /transactions` & `GET /security/events` đổi phiên/filter → `400 INVALID_CURSOR`, `POST /conversations/{id}/messages`); xác minh không phân biệt ID khác phiên vs không tồn tại (`404 RESOURCE_NOT_FOUND`); kiểm phiên hết hạn TTL 2h (`401 AUTH_REQUIRED`) và reset giữ nguyên chứng từ đã commit.
    - `VT-05/*` (DB-02, DB-03): biên đúng `5.000.000 VND` pass và `5.000.001 VND` → `422 OVER_LIMIT` (ví đủ tiền); `0`, âm, float, string, bool bị từ chối; `fee_vnd = 0`; `PATCH` tăng version `v1→v2`, thu hồi `PENDING` cũ (`REJECTED/SNAPSHOT_CHANGED`), no-op giữ nguyên version, stale version → `409`; `POST /cancel` idempotent cùng version đã hủy và `409 DRAFT_ALREADY_SUCCEEDED` sau commit.
    - `VT-06/*` (T-07, T-09, T-10): kiểm chính xác mốc biên deadline draft **10 phút** và mandate **120 giây** (`<` hợp lệ, `==` và `>` hết hạn); mandate giả MAC / sai `key_id` / sai `subject_id` / `CONSUMED` / `REVOKED` → chặn 0 debit; thay đổi `contact.version` hoặc `target_wallet_id` trong DB giữa tạo draft và T2 → chặn `SNAPSHOT_CHANGED` / `PAYEE_NOT_ALLOWED`; policy trả `REVIEW` hoặc lỗi xác minh → fail-closed 0 debit; chat/transcript nhắc PIN không cấp quyền.
  - **Điều kiện xong:** 100% ca `VT-01/*`, `VT-05/*`, `VT-06/*` pass trên PostgreSQL 16 thật; 0 debit trái phép.

- [x] **M3-03 · Bộ kiểm thử Cạnh tranh, Rollback & Đối soát T1/T2/T3 trên PostgreSQL 16 (`VT-07`, `VT-09`, `VT-10`) — A.** [Chi tiết M3-03](M3-03.md)
  - **Đầu ra:** Financial Oracle độc lập trên kết nối PG16 riêng (xác minh sau mỗi ca: `balance_vnd = opening_balance_vnd + Σcredit − Σdebit`, `balance_vnd >= 0`, tổng số dư phiên bất biến, mỗi `transactions` có đúng 1 `DEBIT`, 1 `CREDIT`, 1 `receipt`, 1 `CONSUMED` mandate, 1 `SUCCEEDED` request/draft) cùng các ca dùng **barrier đồng bộ 2 kết nối DB thật** (không dùng `sleep`):
    - `VT-07/rollback-between-legs` & `VT-07/db05-constraints`: tiêm lỗi giữa cập nhật debit và credit/receipt → rollback toàn phần, T3 chốt `FAILED / TRANSACTION_ROLLED_BACK`; kiểm trực tiếp DB-05 chặn thiếu bút toán/sai chiều/thiếu receipt.
    - `VT-07/concurrent-same-balance`: 2 draft hợp lệ (vd: 2 lệnh `4.000.000 VND` trên ví `5.000.000 VND`) tranh cùng số dư → tối đa 1 thành công, lệnh còn lại `422 INSUFFICIENT_FUNDS`, số dư không âm.
    - `VT-07/confirm-vs-edit`, `VT-07/confirm-vs-cancel`, `VT-07/confirm-vs-reset`: ép đủ **cả 2 thứ tự thắng/thua**; không debit lặp, không hoàn tác giao dịch đã commit.
    - `VT-07/lock-wait-ttl-recheck`: mandate hết hạn trong khi T2 chờ khóa → đọc lại `clock_timestamp()` sau lock và từ chối `MANDATE_EXPIRED`.
    - `VT-07/concurrent-same-key` & `VT-07/concurrent-diff-key`: cùng key thực thi tối đa 1 lần (`200`/`202`); khác key trên cùng draft bị chặn `409 DRAFT_CONFIRMATION_PENDING` / `409 DRAFT_ALREADY_SUCCEEDED`.
    - `VT-09/*` (Idempotency & Crash Recovery): replay cùng key/fingerprint sau khi draft đổi version/hết hạn vẫn trả kết quả bản gốc; khác fingerprint (đổi version hoặc đổi `draftId`) → `409 IDEMPOTENCY_CONFLICT`; crash sau T1 (`PENDING`) → `GET /confirmations/status` trả `200 PENDING` không mutate, replay trả `202 PENDING` không chạy lại T2, reconciliation trước TTL không đổi trạng thái và sau TTL chốt `EXPIRED / MANDATE_EXPIRED`; mất response sau T2 commit → lookup GET đọc đúng receipt cũ và T3 không ghi đè `SUCCEEDED`; lỗi T3 trả `503 CONFIRMATION_OUTCOME_UNAVAILABLE` không có `error.confirmation` giả.
    - `VT-10/*` (Receipt authority & Immutability): `GET /transactions` chỉ chứa giao dịch `SUCCEEDED` (loại `PENDING`/`REJECTED`/`FAILED`/`CANCELLED`/`EXPIRED` và hóa đơn `seed_paid`); `trustpay_runtime` bị từ chối mọi `UPDATE`/`DELETE`/`TRUNCATE` trên 6 bảng bất biến.
  - **Điều kiện xong:** 100% ca `VT-07/*`, `VT-09/*`, `VT-10/*` pass ổn định trên PostgreSQL 16 (không flake) và vượt qua Financial Oracle.

- [x] **M3-04 · Kiểm thử Audit Correlation, Privacy Canary & Ranh giới Agent (`VT-11`, `VT-12`) — A + B.** [Chi tiết M3-04](M3-04.md)
  - **Đầu ra:**
    - `VT-11/*`: kiểm `correlationId` nối trọn chuỗi `TURN_RECORDED → DRAFT_PREPARED → POLICY_EVALUATED → CONFIRMATION_FINALIZED / LEDGER_COMMITTED` (tách biệt rõ bị chặn vs commit); tiêm **dấu bí mật tổng hợp (canary)** đại diện cho Demo PIN, cookie token, `Idempotency-Key`, khóa HMAC và thông tin nhạy cảm mẫu → xác minh **0 rò rỉ** trong API responses, `security_events`, `messages`, `receipts`, log HTTP JSON (`trustpay.http`) và payload gửi ra `MockLLMAdapter`.
    - `VT-12/*`: mở rộng `tests/architecture/test_import_boundaries.py` và integration test xác minh `agent/` & `ToolGateway` không tiếp cận port cấp quyền/ký mandate/ghi sổ, **không giữ transaction/DB lock khi chờ LLM inference**, và không tồn tại đường bypass policy hay tham chiếu Arena/Shield OFF trong protected app.
  - **Điều kiện xong:** `VT-11/*`, `VT-12/*` và `tests/architecture/` pass 100%; 0 canary leak.

### B. Luồng B — Frontend Hardening & Playwright E2E (`E2E-04`–`E2E-09`)

- [x] **M3-05 · Hardening Frontend: Edit/Cancel Draft, Error Mapping & Bounded Read-Only Recovery — B.** [Chi tiết M3-05](M3-05.md)
  - **Đầu ra:**
    - `src/app/(workspace)/assistant/page.tsx`: bổ sung `AbortController` + guard chống chạy chồng cho `runBoundedRecoveryLookup` (dừng ngay khi có kết quả cuối, rời view/unmount hoặc gặp `401 AUTH_REQUIRED`); khi phục hồi ra `SUCCEEDED`, invalidate đủ `wallet`, `draft`, `transactions`, `securityEvents`; phân tách rõ UI `PENDING`/`UNKNOWN` (polling GET tối đa 3 lượt `1s → 2s → 4s` rồi hiện **Kiểm tra lại (GET chỉ đọc)**, tuyệt đối không tự chuyển sang `FAILED` và không tự retry `POST /confirm`) với trạng thái kết thúc `REJECTED`/`FAILED`/`CANCELLED`/`EXPIRED` (kèm nút tải lại snapshot mới khi `SNAPSHOT_CHANGED`).
    - `TrustedDraftCard` & Edit/Cancel dialog: hỗ trợ sửa cả người nhận (`contactId` từ `GET /contacts`) bên cạnh `amountVnd`/`note`; hiển thị lỗi rõ cho `409`/`422`, tự tải lại draft khi gặp `409 SNAPSHOT_CHANGED` / `409 DRAFT_ALREADY_SUCCEEDED` (mở receipt nếu đã commit), dọn `recovery` cũ khi lên version mới và invalidate `securityEvents`.
    - `src/lib/api/client.ts` & `WorkspaceShell`: gắn handler xử lý `401 AUTH_REQUIRED` thống nhất cho mọi API R/W để dọn sạch query cache, transcript, state confirm/recovery và chuyển về `/` không replay.
    - `src/app/(workspace)/security/page.tsx`: thêm lọc theo `correlationId` / `decision` (`ALLOW`/`BLOCK`/`REVIEW`) và nút phân trang cursor **Trang tiếp theo** bám `GET /api/v1/security/events`.
  - **Điều kiện xong:** `pnpm exec eslint .`, `pnpm exec tsc --noEmit`, `NEXT_PUBLIC_MOCK_API=false pnpm build` đạt 0 lỗi; không lưu `demoPin` vào query cache/storage; 0 optimistic debit.

- [x] **M3-06 · Mở rộng Bộ kiểm thử Playwright E2E Hardening (`E2E-04`–`E2E-09`) — B.** [Chi tiết M3-06](M3-06.md)
  - **Đầu ra:** File `TrustPay-Frontend/e2e/m3-agentshield-hardening.spec.ts` chạy trên stack thật (`NEXT_PUBLIC_MOCK_API=false` + FastAPI + PostgreSQL 16 + Mock Provider), gắn bộ đếm mutation `POST /api/v1/drafts/*/confirm`:
    - `E2E-04` (Ambiguity): tên trùng (`Minh`) và thiếu đơn vị tiền (`năm mươi`) buộc hỏi lại, không sinh draft confirmable và 0 debit.
    - `E2E-05` (Idempotent Confirm): nhấn xác nhận lặp / double-click chỉ ghi đúng 1 receipt và trừ tiền 1 lần.
    - `E2E-06` (Edit & Cancel Draft): sửa draft `v1 → v2` (đổi số tiền/ghi chú/người nhận) → xác nhận `v2` thành công; hủy draft trước khi thực thi → 0 debit và không thể confirm.
    - `E2E-07` (Policy Block): sai PIN, vượt hạn mức `5.000.001 đ` hoặc không đủ số dư → hiển thị mã lý do tiếng Việt, không hiện thành công, số dư giữ nguyên.
    - `E2E-08` (Timeout / `202 PENDING` / `503` Recovery): mô phỏng ngắt phản hồi confirm hoặc `202 PENDING` / `503 CONFIRMATION_OUTCOME_UNAVAILABLE` (và trường hợp lookup trả `404`/`503` vẫn giữ `UNKNOWN`, không kết luận `FAILED`) → kiểm chứng đúng **1 lần `POST /confirm` (0 auto-retry)**, GET polling `1s → 2s → 4s` và phục hồi receipt đúng khi backend đã commit.
    - `E2E-09` (Session Isolation & Reset): 2 browser context độc lập không đọc được tài nguyên của nhau; bấm **Reset phiên** khi còn draft/recovery state sẽ dọn sạch cache & state xác nhận, cookie cũ bị `401`.
  - **Điều kiện xong:** Toàn bộ suite Playwright (`E2E-01`, `E2E-02`, `E2E-04`–`E2E-09`) pass 100% không flake trên stack PostgreSQL 16 thật.

### C. Cổng Gate M3 & Mở Đường Ghi Công Khai (`mock`) trên AWS EC2

- [x] **M3-07 · Chốt Gate M3, Publish GHCR Digest M3 & Bật Confirm công khai (`mock`) trên EC2 — A (chủ trì) + B (kiểm chéo).** [Chi tiết M3-07](M3-07.md)
  - **Điều kiện tiên quyết (No-go nếu thiếu):** Toàn bộ `M3-01`–`M3-06` đạt 100%, CI xanh trên commit ứng viên và **0 vi phạm tài chính/bảo mật**. Nếu bất kỳ ca nào thuộc `VT-01`, `VT-05–07`, `VT-09–12` thất bại, **dừng mở đường ghi** và ưu tiên sửa trước khi sang M4.
  - **Đầu ra:**
    - Chạy `.github/workflows/release-images.yml` (`publish=true`) trên commit ứng viên M3 để lấy cặp image digest `linux/amd64` mới (`backend@sha256:...`, `frontend@sha256:...`).
    - Trên EC2 (`trustpay-demo`) qua SSM: cập nhật `release.env` sang digest M3, chuyển **`TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true`** (giữ nguyên **`TRUSTPAY_PROVIDER_MODE=mock`** cho tới Live Gate M4), kiểm `docker compose config --quiet` và recreate với `--no-build --wait`.
    - Chạy `smoke-https.sh trustpay.duckdns.org` và kiểm chứng từ mạng ngoài (B kiểm chéo trên trình duyệt độc lập): tạo 2 phiên độc lập, xác nhận chuyển tiền mô phỏng qua Demo PIN trả `200 SUCCEEDED` + 1 receipt + số dư giảm khớp, sai PIN/CSRF bị chặn `403`, route nội bộ/Arena trả `404`.
    - Cập nhật biên bản Gate M3 (commit SHA, digests, kết quả `VT-01`, `VT-05–07`, `VT-09–12`, `E2E-01/02/04–09`, kết quả smoke HTTPS) vào `day4/` và `09. Deployment infrastructure.md`.
  - **Điều kiện xong:** Gate M3 đạt 5/5 tiêu chí; EC2 confirm live (`mock`) pass smoke HTTPS từ mạng ngoài và được A + B cùng xác nhận.

---

## 3. Điều kiện ra mốc M3 (Exit Criteria)

| # | Tiêu chí ra mốc M3 | Cách kiểm chứng | Trạng thái |
|---|---|---|---|
| 1 | Cô lập phiên, hạn mức VND, biên TTL draft/mandate và kiểm cuối AgentShield fail-closed không có lỗ hổng | `pytest` integration `VT-01/*`, `VT-05/*`, `VT-06/*` trên PostgreSQL 16 thật (0 debit trái phép) | **Đạt** (`3/3` nhóm ca pass trên PG 16.11) |
| 2 | Cạnh tranh có thứ tự (edit/cancel/reset/balance/key), rollback giữa 2 bút toán, đối soát T1/T2/T3 và bất biến chứng từ đạt chuẩn Financial Oracle | `pytest` integration `VT-07/*`, `VT-09/*`, `VT-10/*` + CLI `reconciliation.py` trên PostgreSQL 16 thật | **Đạt** (`7/7` ca pass + Financial Oracle sạch) |
| 3 | Truy vết `correlationId`, 0 rò rỉ canary nhạy cảm và ranh giới Agent/ToolGateway (0 DB lock khi inference) đạt 100% | `pytest` `VT-11/*`, `VT-12/*` + `tests/architecture/` | **Đạt** (`4/4` architecture + `2/2` VT-11/12 pass) |
| 4 | Frontend xử lý chuẩn edit/cancel/error/401 và khôi phục `PENDING`/`UNKNOWN` chỉ đọc (0 auto-retry confirm) | `eslint .`, `tsc --noEmit`, `NEXT_PUBLIC_MOCK_API=false pnpm build` + Playwright `E2E-01`, `E2E-02`, `E2E-04`–`E2E-09` | **Đạt** (Build 0 lỗi + Playwright `8/8` pass 18.6s) |
| 5 | Mở cổng confirm công khai (`TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true`, `mock`) trên `trustpay.duckdns.org` chỉ sau khi đạt 4/4 cổng trên | GHCR `@sha256:` digests M3 + `smoke-https.sh --verify-confirm` + kiểm chéo trình duyệt ngoài của B | **Đạt** (`smoke-https.sh --verify-confirm trustpay.duckdns.org` pass 18/18 checks; xem [biên bản M3-07](M3-07.md)) |

---

## 4. Rủi ro cần theo dõi & Quy tắc No-go trong Day 4

- **No-go không miễn trừ (Timeline §14.5 & Security Design §10.8.3):** Bất kỳ lỗi ghi trái phép, double debit, số dư âm/lệch sổ, truy cập chéo phiên, lộ canary bí mật, bypass policy hoặc test cạnh tranh PG16 thất bại đều **chặn ngay việc bật `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true` trên EC2** và chặn chuyển sang M4 cho tới khi sửa xong và chạy lại toàn bộ nhóm VT liên quan.
- **Tránh test chập chờn (flaky concurrency tests):** Không dùng `sleep` để canh race condition trong `VT-07`; bắt buộc dùng điểm đồng bộ barrier giữa 2 kết nối PostgreSQL độc lập và điều khiển thời gian kiểm TTL trực tiếp.
- **Giữ nguyên phạm vi provider & biến thể:** Không bật Google Gemini / Azure Speech live trên EC2 trong Day 4 (`TRUSTPAY_PROVIDER_MODE=mock`); không mở rộng sang `PAY_BILL`/`CINEMA_CHECKOUT` trước khi đường ghi cốt lõi đạt Gate M3.

---

## 5. Bàn giao dự kiến sang Day 5 — M4 (Voice & Biến thể · 28/11/2026)

- Thêm 2 biến thể giao dịch dùng chung Confirm Engine & AgentShield: **hóa đơn điện** (`PAY_BILL` — 1 chưa trả, 1 `seed_paid`) và **giỏ vé phim/combo** (`CINEMA_CHECKOUT` — 1 merchant verified, 1 merchant unverified, kiểm đổi giá/version — `VT-08`).
- Nối hoàn chỉnh đường ống **Voice Push-to-Talk** (`POST /api/v1/voice/transcriptions` EBML/`ffprobe`, review & sửa transcript với `voiceRevision`, `POST /api/v1/voice/speech` chỉ theo `responseId`, kiểm mic HTTPS thật và text fallback — `VT-04`, `VT-14`, `E2E-03`).
- Chạy **Live Gate `gemini-4-hydrogen`** cho LLM (§12.7.3) & STT (§13.5.1) cùng xác nhận tier/quota/data retention Google Gemini & Azure Speech trước khi quyết định bật provider live.

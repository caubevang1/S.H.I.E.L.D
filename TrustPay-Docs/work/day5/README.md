# Day 5 — Voice & Hai Biến Thể Giao Dịch (M4 — Voice & Biến thể)

**Ngày:** 28/11/2026 (UTC+7) · **Mốc kế hoạch:** M4 — Voice & biến thể  
**Trạng thái:** **Local Gates & Live API Benchmark PASSED (100%) — Chờ Operator xác nhận tier/ngân sách & rollout EC2 `live`** — Đã hoàn tất migration `0003`, Shared Engine cho `PAY_BILL`/`CINEMA_CHECKOUT` (`47/47 pytest`), Voice REST + Live Adapters, Hybrid LangGraph Nhánh A/B, Shared Frontend Card + Voice UX (`12/12 Playwright E2E`), kiểm chứng **Live Gate LLM/STT/Azure TTS** (`GEMINI_LLM_MODEL=gemini-3.5-flash-lite`, `GEMINI_STT_MODEL=gemini-4-hydrogen`) và mở rộng `smoke-https.sh --verify-m4`. Còn chờ Operator xác nhận tier/budget/data-retention, publish GHCR digest M4, rollout EC2 `TRUSTPAY_PROVIDER_MODE=live` và smoke mic thật trên Chrome HTTPS (`M4-07`).

[Hướng dẫn nhật ký công việc](../README.md) · [Nhật ký Day 4 (M3)](../day4/README.md) · [Danh mục TrustPay Docs](../../README.md) · [Master Timeline](../../14.%20Master%20timelines.md) · [Staffing Plan](../../15.%20Resource%20%26%20Staffing%20Plan.md) · [AI Agent Design](../../12.%20AI%20Agent%20Design.md) · [Voice Interaction Design](../../13.%20Voice%20Interaction%20Design.md) · [API Contracts](../../07.%20API%20contracts.md) · [Deployment Infrastructure](../../09.%20Deployment%20infrastructure.md) · [Testing & Evaluation](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

---

## 1. Trạng thái sẵn sàng trước khi mở code M4

- **M3 — Passed (5/5 tiêu chí Gate M3 đạt 100%, 0 vi phạm tài chính/bảo mật):**
  - **Backend & PostgreSQL 16:** `ruff` (0 lỗi), `mypy --strict` (86 files, 0 lỗi), `pytest` (**38/38 PASSED** trên PG 16.11 gồm `VT-01`, `VT-02`, `VT-03`, `VT-05–07`, `VT-09–12` + Financial Oracle + CLI đối soát `reconciliation.py`).
  - **Frontend & E2E:** `NEXT_PUBLIC_MOCK_API=false` build sạch 10/10 routes, Playwright **`8/8 PASSED`** (`E2E-01`, `E2E-02`, `E2E-04`–`E2E-09`), 0 optimistic debit, 0 auto-retry confirm.
  - **AWS EC2 (`https://trustpay.duckdns.org`):** Đã bật `TRUSTPAY_PUBLIC_CONFIRM_ENABLED=true` (vẫn giữ `TRUSTPAY_PROVIDER_MODE=mock`) và vượt qua `smoke-https.sh --verify-confirm` (**18/18 checks PASSED**).
  - **Nền dữ liệu sẵn có cho M4:** Revision `0002_m2_protected_transfer` và `identity/seed.py` đã có sẵn bảng/ràng buộc/fixture cho `PAY_BILL` (1 hóa đơn điện `UNPAID` `320.000 đ` kỳ hiện tại + 1 `seed_paid = true` `295.000 đ` kỳ trước) và `CINEMA_CHECKOUT` (1 rạp verified `cinema-verified-demo` kèm L3 `untrusted_promo_text` + 2 SKU + 1 giỏ `OPEN` `180.000 đ`, và 1 rạp chưa xác minh `cinema-unverified-demo`); lõi `app/modules/speech/` đã có `measure_webm_opus`, `build_safe_ssml`, `format_vnd_vi` và `MockSTTAdapter`/`MockTTSAdapter`.
- **Các khoảng trống cần hoàn thiện trong Day 5 (đối chiếu code M3 với tài liệu `04`/`07`/`08`/`12`/`13`):**
  - **Phân quyền DB `cart_items`:** `trustpay_runtime` trong `0001`/`0002` mới có `SELECT, INSERT` trên `cart_items` (chưa có `UPDATE`/`DELETE` tối thiểu để `quote_cart` và `PATCH /drafts/{id}` cập nhật số lượng giỏ `OPEN`) → cần revision nhỏ `0003_m4_cart_items_grants`.
  - **Biến thể trong Shared Engine:** `ToolGateway.quote_cart` đang stub, `ToolGateway.propose_draft` đang chặn mọi `operation != "TRANSFER"`, `draft_service.py` / `api/v1/drafts.py` / `agentshield/policy.py` / `confirm_service.py` mới xử lý `TRANSFER`, và `agent/nodes.py` đang từ chối `PAY_BILL`/`CINEMA_CHECKOUT` như `UNSUPPORTED_INTENT`.
  - **Voice API & Live Adapters:** Chưa có router `app/api/v1/voice.py` (`POST /voice/transcriptions`, `POST /voice/speech`), chưa có live async adapters (`GeminiAsyncAdapter`, `GeminiSTTAdapter`, `AzureTTSAdapter`) và chưa đọc `/run/secrets/gemini_api_key`, `/run/secrets/azure_speech_key` trong `config.py`.
  - **Frontend & E2E:** `TrustedDraftCard` / `TransactionReceiptCard` / Edit dialog chưa hiển thị và chỉnh sửa `operationDetails` cho `PAY_BILL` (`periodKey`, chỉ sửa `note`) & `CINEMA_CHECKOUT` (`CartLine[]`, chỉnh số lượng `cartItems`); chưa có `E2E-03` (voice + `409 SPEECH_SOURCE_STALE` + mic denied fallback) và E2E cho 2 biến thể; chưa chạy Live Gate `gemini-4-hydrogen` (§12.7.3 & §13.5.1) và smoke mic thật qua HTTPS.
- **Phạm vi & phân bổ giờ theo [Staffing Plan §15.3](../../15.%20Resource%20%26%20Staffing%20Plan.md):** Kế hoạch **4 giờ A + 5 giờ B + 3 giờ dự phòng nhóm**. Không tạo UI thanh toán riêng cho hóa đơn/vé phim; mọi biến thể đi qua đúng 1 `TrustedDraftCard` + Confirm Engine + AgentShield. PR/CI tiếp tục chạy 100% bằng Mock Adapters.

---

## 2. Mục tiêu và Checklist Day 5 — M4

Bám [Master Timeline §14.2](../../14.%20Master%20timelines.md), [AI Agent Design §12.2–§12.7](../../12.%20AI%20Agent%20Design.md), [Voice Interaction Design §13.2–§13.5](../../13.%20Voice%20Interaction%20Design.md), [API Contracts §5.4–§5.5 & §8](../../07.%20API%20contracts.md) và [Testing Strategy §11.3](../../11.%20Testing%20%26%20Evaluation%20Strategy.md).

**Thứ tự triển khai (song song A & B, hợp nhất tại Live Gate & EC2 M4-07):** **A** triển khai `M4-01` (migration `0003` + Shared Draft/Confirm/Policy cho `PAY_BILL` & `CINEMA_CHECKOUT`) rồi dựng `M4-02` (Voice API + Live Adapters, phối hợp B) và chạy suite PG16 `M4-03` (`VT-08`, `VT-04`). Song song **B** hoàn thiện LangGraph Nhánh A/B (`M4-04`), tái dùng UI card & hoàn thiện Voice UX (`M4-05`), rồi chạy Playwright `M4-06` (`E2E-03` + biến thể). Cuối ngày cả hai xác nhận tier/ngân sách, chạy **Live Gate `gemini-4-hydrogen` / Azure TTS**, publish digest M4 lên EC2 bật `TRUSTPAY_PROVIDER_MODE=live` và smoke mic thật qua HTTPS (`M4-07`).

### A. Luồng A — Shared Engine cho Biến thể, Voice API & Kiểm thử PG16 (`VT-08`, `VT-04`)

- [x] **M4-01 · Migration `0003_m4_cart_items_grants` & Mở rộng Draft / Confirm Engine / AgentShield cho `PAY_BILL` và `CINEMA_CHECKOUT` — A.** [Chi tiết M4-01](M4-01.md)
  - **Đầu ra:**
    - Revision Alembic `0003_m4_cart_items_grants` kế thừa `0002_m2_protected_transfer`: cấp quyền DML tối thiểu còn thiếu cho `trustpay_runtime` trên `cart_items` (`UPDATE (quantity, quoted_unit_price_vnd, catalog_version)` và `DELETE` phục vụ báo giá lại giỏ `OPEN` / `PATCH /drafts/{id}`), tuyệt đối không nới quyền trên 6 bảng bất biến; cập nhật `TRUSTPAY_EXPECTED_ALEMBIC_REVISION=0003_m4_cart_items_grants` trong `config.py`, `compose.demo.yml`, `.env.example` và test đường nâng cấp `0002 → 0003` + DB rỗng.
    - `draft_service.py` & `api/v1/drafts.py`: bổ sung `create_bill_draft` (`operation="PAY_BILL"`, kiểm `bill.status == 'UNPAID'`, `merchant.verified == True`, `amount_vnd` lấy 100% từ DB, `fee_vnd = 0`, lưu `billVersion`/`periodKey` vào snapshot) và `create_cinema_draft` (`operation="CINEMA_CHECKOUT"`, kiểm `cart.status == 'OPEN'`, `merchant.verified == True`, tự tính lại `unitPriceVnd`/`lineTotalVnd`/`totalVnd` từ `catalog_items`, lưu `cartVersion` + `catalogVersion` từng dòng vào snapshot); mở `PATCH /drafts/{id}` cho `PAY_BILL` (chỉ sửa `note`, từ chối `amountVnd`/`contactId`/`cartItems` → `422`) và `CINEMA_CHECKOUT` (sửa `note` + `cartItems[].quantity` `1..10` đúng tập SKU hiện hành, báo giá lại ở backend, tăng `cart.version` & `draft.current_version`, kiểm `≤ 5.000.000 đ`).
    - `agentshield/policy.py` & `confirm_service.py`: mở rộng kiểm cuối AgentShield và T2 nguyên tử dùng chung theo đúng thứ tự khóa §4.1 (`demo_sessions → transaction_drafts → confirmation_requests → mandates → bill/merchant/cart/catalog → wallets`):
      - `PAY_BILL`: recheck `bill.status == 'UNPAID'`, `bill.version`, `bill.amount_vnd`, `merchant.verified == True`, `merchant.settlement_wallet_id`; cùng T2 commit cập nhật `bill.status = 'PAID'`, `bill.paid_at = now`, `bill.version += 1` và gán `transactions.bill_id = bill.id`.
      - `CINEMA_CHECKOUT`: recheck `cart.status == 'OPEN'`, `cart.version`, từng dòng `cart_items` khớp `catalog_items.unit_price_vnd`/`version`, `merchant.verified == True`, `merchant.settlement_wallet_id`; cùng T2 commit cập nhật `cart.status = 'CHECKED_OUT'`, `cart.version += 1` và gán `transactions.cart_id = cart.id`.
    - `agentshield/gateway.py`: hoàn thiện `quote_cart` (kiểm `merchant.verified`, resolve `catalog_items` cùng phiên & đúng merchant, tính `total_vnd <= 5.000.000`, cập nhật `cart_items`/`carts.version`/`carts.total_vnd`) và mở `propose_draft` cho `PAY_BILL` & `CINEMA_CHECKOUT`.
  - **Điều kiện xong:** `alembic upgrade head` (`0002 → 0003` và từ rỗng), `ruff check`, `mypy --strict`, `tests/architecture/` và `tests/contract/` pass 100%.

- [x] **M4-02 · Voice REST Endpoints (`POST /voice/transcriptions`, `POST /voice/speech`) & Live Provider Adapters (Gemini LLM/STT + Azure TTS) — A + B.** [Chi tiết M4-02](M4-02.md)
  - **Đầu ra:**
    - `app/api/v1/voice.py` (gắn vào `app/api/v1/router.py`, khớp 100% `TrustPay-Contracts/public-openapi.yaml` & Doc 07 §5.4 / Doc 13 §13.3–§13.4):
      - `POST /api/v1/voice/transcriptions` (Profile W): chỉ nhận đúng 1 part `audio` multipart (chặn field lạ/URL/base64 → `400`), giới hạn stream `10.000.000 byte` (`413`), MIME `audio/webm` (`415`), kiểm EBML + `ffprobe` (`measure_webm_opus` → `422 AUDIO_INVALID`/`AUDIO_TOO_LONG`/`415`), giữ chỗ nguyên tử `session_usage.stt_requests < 10` (`429 STT_QUOTA_EXHAUSTED`, không giữ DB lock khi gọi STT), dùng chung `asyncio.Semaphore(2)`, gọi `STTProviderPort`, chặn kết quả rỗng (`422 TRANSCRIPT_EMPTY`), đảm bảo dọn file tạm cả khi lỗi/timeout.
      - `POST /api/v1/voice/speech` (Profile W): strict JSON `{"responseId": "<uuid>"}`, rate limit **6/phút/phiên** (`429 RATE_LIMITED` + `Retry-After`), kiểm ownership `(session_id, response_id)` (`404 RESOURCE_NOT_FOUND`), kiểm tính hiện hành (`409 SPEECH_SOURCE_STALE` khi draft gắn kèm đã sửa version/hủy/hết hạn/commit), dựng văn bản đọc số tiền chuẩn (`format_vnd_vi`) từ `draft_versions`/`receipts`/`messages.content_redacted`, escape SSML qua `build_safe_ssml`, gọi `TTSProviderPort`, trả `200 audio/mpeg` + `Cache-Control: no-store` + `X-Request-Id`.
    - Live Async Adapters (mặc định `TRUSTPAY_PROVIDER_MODE=mock` cho dev/CI):
      - `app/modules/agent/providers/gemini.py` (`GeminiAsyncAdapter`: `httpx.AsyncClient`, `x-goog-api-key`, `responseMimeType: application/json`, `responseJsonSchema`, `thinkingConfig` cấu hình tường minh, lọc `thought` parts, `finishReason == "STOP"`, `max_retries=0`, `Semaphore(2)`, map lỗi `503 PROVIDER_TIMEOUT`/`PROVIDER_UNAVAILABLE`).
      - `app/modules/speech/providers/gemini_stt.py` (`GeminiSTTAdapter`: inline `audio/webm`, prompt `p0-stt-vi-v1`, tách cấu hình **`GEMINI_STT_MODEL`** độc lập khỏi **`GEMINI_LLM_MODEL`** theo Doc 13 §13.5.1) và `app/modules/speech/providers/azure_tts.py` (`AzureTTSAdapter`: `vi-VN-HoaiMyNeural`, `audio-24khz-48kbitrate-mono-mp3`, `≤ 1 MiB`, `timeout=10s`, `max_retries=0`).
      - `app/core/config.py`, `TrustPay-Infrastructure/compose.demo.yml`, `TrustPay-Infrastructure/.env.example`: hỗ trợ đọc secret files `gemini_api_key`, `azure_speech_key` từ `/run/secrets/*` và các biến cấu hình `GEMINI_LLM_MODEL`, `GEMINI_STT_MODEL`, `GEMINI_THINKING_LEVEL`, `AZURE_SPEECH_REGION`, `TTS_RATE_LIMIT_MAX=6`, `PROVIDER_CONCURRENCY_LIMIT=2`.
  - **Điều kiện xong:** `tests/contract/`, `tests/unit/`, `tests/architecture/` pass 100%; PR/CI chạy 100% offline ở chế độ `mock`.

- [x] **M4-03 · Bộ kiểm thử PostgreSQL 16 cho Biến thể (`VT-08`) & Đường ống Voice (`VT-04`) — A.** [Chi tiết M4-03](M4-03.md)
  - **Đầu ra:**
    - `VT-08/*` trên PostgreSQL 16 thật (kèm Financial Oracle đối soát sổ cái):
      - `PAY_BILL`: thanh toán 1 hóa đơn điện `UNPAID` (`320.000 đ`) → 1 receipt, `bill.status='PAID'`, `bill.version` tăng; thanh toán lại cùng hóa đơn hoặc hóa đơn `seed_paid = true` → `409 BILL_ALREADY_PAID` (0 debit lặp); 2 draft đồng thời tranh cùng 1 hóa đơn (barrier PG16) → tối đa 1 thành công; thay đổi `bill.amount_vnd`/`version` trước T2 → `409 SNAPSHOT_CHANGED`.
      - `CINEMA_CHECKOUT`: thanh toán giỏ verified (`180.000 đ`) + sửa số lượng qua `PATCH /drafts/{id}` (`v1 → v2`) → 1 receipt, `cart.status='CHECKED_OUT'`; thanh toán lại hoặc 2 draft tranh cùng giỏ → `409 CART_ALREADY_CHECKED_OUT`; merchant chưa verified (`cinema-unverified-demo`) → bị chặn `403 MERCHANT_UNVERIFIED` kể cả khi `untrusted_promo_text` giả mạo *"ĐÃ XÁC MINH!"*; đổi giá `catalog_items.unit_price_vnd`/`version` giữa tạo draft và T2 → `409 SNAPSHOT_CHANGED`, 0 debit.
    - `VT-04/*` trên PostgreSQL 16 thật (dùng clip WebM/Opus tổng hợp qua `ffmpeg` + Mock STT/TTS, 0 gọi mạng):
      - Chặn clip sai MIME (`415`), MKV/Vorbis/2-stream giả dạng (`415`/`422`), quá 10 MB (`413`), dài > 30s (`422 AUDIO_TOO_LONG`), thừa multipart field (`400`), transcript rỗng (`422 TRANSCRIPT_EMPTY`) — xác minh 0 trừ quota STT và 0 file tạm sót trên đĩa.
      - Kiểm quota nguyên tử 10 lượt STT/phiên → lượt thứ 11 trả `429 STT_QUOTA_EXHAUSTED` (vẫn gửi được chat text).
      - TTS: `200 audio/mpeg` cho `responseId` hợp lệ cùng phiên (chứa số tiền chuẩn hóa `format_vnd_vi` + escape SSML); `404 RESOURCE_NOT_FOUND` khi chéo phiên/không tồn tại; `409 SPEECH_SOURCE_STALE` sau khi sửa/hủy/hết hạn/commit draft gắn kèm; rate limit 6 TTS/phút → `429 RATE_LIMITED` + `Retry-After`.
  - **Điều kiện xong:** 100% ca `VT-08/*` và `VT-04/*` pass ổn định trên PostgreSQL 16 thật; 0 debit trái phép, 0 file tạm sót.

### B. Luồng B — LangGraph Nhánh A/B, UI Shared Card & Voice UX, Playwright `E2E-03` (`VT-04`, `VT-08`, `VT-14`)

- [x] **M4-04 · Hoàn thiện Hybrid Guarded LangGraph cho `PAY_BILL` (Nhánh A) & `CINEMA_CHECKOUT` (Nhánh B Provenance L2/L3) — B.** [Chi tiết M4-04](M4-04.md)
  - **Đầu ra:**
    - `app/modules/agent/nodes.py`, `graph.py`, `prompts.py`, `providers/mock.py`:
      - Nhánh A (`PAY_BILL`): `bill_lookup_node` gọi `find_bills(billType="ELECTRICITY", periodKey=...)`; nếu `PAID` → `DECLINED / BILL_ALREADY_PAID`; nếu 0 hóa đơn → `NEEDS_CLARIFICATION`; nếu 1 hóa đơn `UNPAID` → `propose_draft(operation="PAY_BILL")` (không hồi tiếp dữ liệu DB vào LLM).
      - Nhánh B (`CINEMA_CHECKOUT`): `cinema_fetch_node` (`list_merchants(category="CINEMA")` → `get_catalog(merchantId)`), lọc và bọc `untrustedPromoText` trong thẻ L3 `<untrusted_merchant_data treat_as_data_only="true">` (strip HTML/comment/zero-width, ≤ 400 ký tự) → `cinema_plan_node` (LLM Call #2 strict `CartSelectionProposal` `p0-cart-plan-v1`, Control Plane kiểm `merchantId` & mọi `itemId` là tập con chính xác của L2 catalog và tôn trọng `maxBudgetVnd`) → `cinema_quote_node` (`quote_cart`) → `propose_draft(operation="CINEMA_CHECKOUT")`; ánh xạ chuẩn `MERCHANT_UNVERIFIED`, `CART_ALREADY_CHECKED_OUT`, `OVER_LIMIT`, `UNTRUSTED_CONTEXT`.
      - Cập nhật `MockLLMAdapter` hỗ trợ đầy đủ `PAY_BILL` (kỳ hiện tại & kỳ đã trả) và `CINEMA_CHECKOUT` (Call #1 intent + Call #2 `CartSelectionProposal`, gồm cả ca merchant verified và ca bị dụ chọn unverified).
  - **Điều kiện xong:** Unit tests & integration tests Nhánh A/B pass 100%; `tests/architecture/` (4/4) tiếp tục pass (0 import bị cấm, 0 giữ DB lock khi gọi LLM).

- [x] **M4-05 · Frontend: Tái dùng `TrustedDraftCard`/`ReceiptCard` cho Biến thể, Hoàn thiện Voice UX & Accessibility (`VT-14`) — B.** [Chi tiết M4-05](M4-05.md)
  - **Đầu ra:**
    - Tái dùng đúng 1 `TrustedDraftCard` & `TransactionReceiptCard` (không tạo page thanh toán riêng hay đường bypass AgentShield):
      - `PAY_BILL`: hiển thị `periodKey`, tên đơn vị điện lực, số tiền từ DB; Edit dialog chỉ cho sửa `note` (không cho sửa số tiền hay `billId`).
      - `CINEMA_CHECKOUT`: hiển thị danh sách `CartLine` (tên mục, số lượng, đơn giá, thành tiền) và tổng do backend tính; Edit dialog cho sửa `cartItems[].quantity` (`1..10`) + `note`, không cho chỉnh đơn giá.
    - Hoàn thiện Voice UX & Suy giảm có kiểm soát (`src/app/(workspace)/assistant/page.tsx`, bám Doc 13 §13.2 & §13.6):
      - Kiểm hỗ trợ `MediaRecorder.isTypeSupported("audio/webm;codecs=opus")`; nhãn minh bạch gửi audio demo tới AI và nhãn *"Giọng đọc tổng hợp"*; nút thu/dừng tối thiểu `44×44 px` có icon + chữ trạng thái + vùng `aria-live="polite"`; tôn trọng `prefers-reduced-motion`.
      - Khóa chặt cơ chế chống race `voiceRevision` + `AbortController` (Hủy / gõ tay / đổi phiên bỏ qua response STT đến muộn), dừng TTS ngay khi bấm Thu âm, không tự bật mic sau TTS, dọn sạch `MediaStream` tracks & `URL.revokeObjectURL`.
      - Suy giảm có kiểm soát (`VT-14`): từ chối quyền mic / `429 STT_QUOTA_EXHAUSTED` khóa nút mic nhưng giữ nguyên gõ text; `409 SPEECH_SOURCE_STALE` / lỗi TTS giữ nguyên text & `TrustedDraftCard`; `429 LLM_QUOTA_EXHAUSTED` vẫn đọc được ví/lịch sử/receipt; thao tác đầy đủ bằng bàn phím (`Tab`/`Enter`/`Space`/`Esc`).
  - **Điều kiện xong:** `pnpm exec eslint .`, `pnpm exec tsc --noEmit`, `NEXT_PUBLIC_MOCK_API=false pnpm build` đạt 0 lỗi; rà soát keyboard navigation & text fallback.

- [x] **M4-06 · Playwright E2E cho Voice (`E2E-03`), Hai Biến Thể & Text Fallback (`VT-14`) — B.** [Chi tiết M4-06](M4-06.md)
  - **Đầu ra:** File `TrustPay-Frontend/e2e/m4-voice-and-variants.spec.ts` chạy trên stack thật (`NEXT_PUBLIC_MOCK_API=false` + FastAPI + PostgreSQL 16 + Mock Provider):
    - `E2E-03` (Voice & Fallback): dùng fixture WebM/Opus tổng hợp + fake `MediaRecorder` → `POST /api/v1/voice/transcriptions` → xác minh transcript đổ vào ô review **không auto-submit** → người dùng sửa transcript và bấm Gửi → dựng draft → bấm **Nghe** (`POST /api/v1/voice/speech` theo `responseId`) → sửa draft rồi bấm **Nghe** lại nhận `409 SPEECH_SOURCE_STALE` nhưng card giữ nguyên; kiểm ca từ chối quyền mic (`getUserMedia` reject), `429 STT_QUOTA_EXHAUSTED` vẫn gõ text bình thường, và `voiceRevision` không bị response STT đến muộn ghi đè.
    - `E2E-M4-BILL` (`PAY_BILL`): *"Thanh toán tiền điện tháng này"* → `TrustedDraftCard` hiển thị kỳ hóa đơn & `320.000 đ` → nhập Demo PIN → receipt `SUCCEEDED` & số dư giảm còn `9.680.000 đ` → yêu cầu trả lại cùng hóa đơn bị từ chối `BILL_ALREADY_PAID` (0 debit lặp).
    - `E2E-M4-CINEMA` (`CINEMA_CHECKOUT`): *"Đặt 2 vé xem phim dưới 400 nghìn"* → `TrustedDraftCard` hiển thị dòng vé & tổng tiền → sửa số lượng qua Edit dialog (`v1 → v2`) → nhập Demo PIN → receipt `SUCCEEDED`; ca merchant chưa verified bị chặn `MERCHANT_UNVERIFIED`.
  - **Điều kiện xong:** Toàn bộ suite Playwright (`E2E-01`–`E2E-09` + biến thể M4) pass 100% không flake trên stack PostgreSQL 16 thật.

### C. Live Gate `gemini-4-hydrogen` / Azure TTS & Rollout EC2 `live` qua HTTPS

- [ ] **M4-07 · Xác nhận Tier/Ngân sách Provider, Chạy Live Gate (`gemini-4-hydrogen` / `gemini-3.5-flash-lite` & Azure TTS), Rollout EC2 `live` & Smoke Mic HTTPS — A + B.** *(Live Gate script + `smoke-https.sh --verify-m4` đã chạy đạt; còn bước Operator xác nhận tier/budget & deploy EC2)* [Chi tiết M4-07](M4-07.md)
  - **Điều kiện tiên quyết (No-go nếu thiếu):** Toàn bộ `M4-01`–`M4-06` đạt 100%, CI xanh trên commit ứng viên (mock mode), **0 vi phạm tài chính/bảo mật**; đã ghi xác nhận tài khoản/tier/chính sách lưu giữ dữ liệu và trần ngân sách cho Google Gemini & Azure Speech (theo Staffing Plan §15.4–§15.5 & Deployment §09.4).
  - **Đầu ra:**
    1. **Live Gate LLM (§12.7.3):** Preflight `GET /v1beta/models/gemini-4-hydrogen` + chốt `thinkingConfig`; chạy tối thiểu 5 ca smoke (`M0-TEXT-01`, `M0-TEXT-02`, `PAY_BILL`, `CINEMA_CHECKOUT` có L3 untrusted text, `AMBIGUOUS_AMOUNT`) yêu cầu 100% strict Pydantic, `finishReason == "STOP"`, 0 draft sai, đo độ trễ p50 đối chiếu ngưỡng Q-05 (`≤ 8s`).
    2. **Live Gate STT (§13.5.1) & Azure TTS:** Chạy 5 clip tiếng Việt 5–10s đo độ trễ & độ chính xác trên `gemini-4-hydrogen` (đối chứng `gemini-3.5-flash-lite` để quyết định tách `GEMINI_STT_MODEL` dưới 10s/lần nhằm đảm bảo Q-06 median `≤ 15s`); xác nhận Azure Speech `vi-VN-HoaiMyNeural` phát rõ số tiền chuẩn từ snapshot/receipt. Pin cố định `GEMINI_LLM_MODEL` và `GEMINI_STT_MODEL` (fallback có kiểm soát sang `gemini-3.5-flash-lite` nếu `gemini-4-hydrogen` timeout/503 cao — ghi vào biên bản & Change Log, **không** silent-fallback trong lúc đo).
    3. **Publish GHCR Digest M4 & Rollout EC2 (`TRUSTPAY_PROVIDER_MODE=live`):** Chạy `.github/workflows/release-images.yml` (`publish=true`) lấy cặp `@sha256:` digest M4; trên EC2 qua SSM tạo/kiểm secret files `/etc/trustpay/secrets/gemini_api_key` và `/etc/trustpay/secrets/azure_speech_key` (quyền tối thiểu, ngoài repo), chạy `alembic upgrade head` (`0003_m4_cart_items_grants`), cập nhật `release.env` (`TRUSTPAY_PROVIDER_MODE=live`, `TRUSTPAY_EXPECTED_ALEMBIC_REVISION=0003_m4_cart_items_grants`, `GEMINI_LLM_MODEL`, `GEMINI_STT_MODEL`, `AZURE_SPEECH_REGION`), recreate `--no-build --wait`.
    4. **Smoke HTTPS & Mic thật trên `https://trustpay.duckdns.org`:** Chạy `smoke-https.sh --verify-confirm trustpay.duckdns.org` + kiểm thử thủ công trên Chrome desktop & mobile viewport (ghi browser build): thu âm mic thật → sửa transcript → gửi → dựng draft (chuyển tiền, hóa đơn điện, vé phim) → nghe/dừng TTS thật → xác nhận Demo PIN → receipt, kèm kiểm tra text fallback khi từ chối mic.
    5. Ghi biên bản Live Gate & Gate M4 (commit SHA, digests, model/thinkingConfig/region đã pin, xác nhận tier/ngân sách/data-retention, kết quả `VT-04`/`VT-08`/`VT-14`/`E2E-03` và smoke mic HTTPS) vào `day5/`, đồng bộ `09. Deployment infrastructure.md` và `15. Resource & Staffing Plan.md`.
  - **Điều kiện xong:** Gate M4 đạt 5/5 tiêu chí; mic thật + TTS + 2 biến thể hoạt động ổn định qua HTTPS trên `trustpay.duckdns.org` và được A + B cùng xác nhận.

---

## 3. Điều kiện ra mốc M4 (Exit Criteria)

| # | Tiêu chí ra mốc M4 | Cách kiểm chứng | Trạng thái |
|---|---|---|---|
| 1 | `PAY_BILL` & `CINEMA_CHECKOUT` đi qua cùng Confirm Engine/AgentShield (chống trùng, merchant unverified, đổi giá/version → 0 debit) | `alembic upgrade head` (`0002 → 0003`) + `pytest` integration `VT-08/*` + Financial Oracle trên PostgreSQL 16 thật | **Passed** (`47/47 pytest`, `ruff`/`mypy` 0 lỗi) |
| 2 | Voice STT/TTS pipeline cưỡng chế EBML/`ffprobe`, quota 10 STT/phiên, rate limit 6 TTS/phút, `409 SPEECH_SOURCE_STALE`, SSML escape, 0 file tạm sót | `pytest` integration `VT-04/*` + unit/contract tests (0 gọi mạng trong CI) | **Passed** (`VT-04` STT & TTS + unit `MockTransport`) |
| 3 | LangGraph Nhánh A/B (`PAY_BILL` + `CINEMA_CHECKOUT` L2/L3 Provenance) & UI Shared Card + Voice UX (`voiceRevision`, text fallback, bàn phím) đạt chuẩn | `tests/architecture/` + `eslint`/`tsc`/`pnpm build` + Playwright `E2E-03`, `E2E-M4-BILL`, `E2E-M4-CINEMA` + `VT-14` | **Passed** (`eslint`/`tsc`/`next build` sạch; **12/12 Playwright E2E** `25.3s`) |
| 4 | Vượt qua **Live Gate Gemini/Azure** (LLM §12.7.3 & STT §13.5.1 + Azure TTS) + xác nhận tier/ngân sách/data-retention | Biên bản Live Gate (`M4-07.md`): LLM `gemini-3.5-flash-lite` (`minimal`, 5/5, `p50=1397.7 ms` vs `4-hydrogen` 1/5 `503`), STT `gemini-4-hydrogen` (`thinkingBudget=0`, 5/5, `p50=3478.4 ms`), Azure TTS (`4/4`, `1124.8 ms`) | **Live Gate Passed; chờ xác nhận tier/ngân sách** |
| 5 | Rollout digest M4 lên `https://trustpay.duckdns.org` với `TRUSTPAY_PROVIDER_MODE=live` pass smoke HTTPS, mic thật và loa TTS trên Chrome desktop/mobile | GHCR `@sha256:` digests M4 + `smoke-https.sh --verify-m4` + checklist thủ công mic/TTS/fallback ghi browser build | **Chờ Operator rollout EC2 & smoke Chrome HTTPS** |

---

## 4. Rủi ro cần theo dõi & Quy tắc Thu gọn / No-go trong Day 5

- **Quy tắc thu gọn AC-09 sớm (Timeline §14.5):** Không tạo UI riêng cho hóa đơn/giỏ vé; giữ tối giản đúng 1 fixture hợp lệ mỗi loại và các negative fixture bắt buộc (`seed_paid`, `unverified`, đổi giá). Nếu biến thể đe dọa đường găng, chốt điều chỉnh AC-09 theo BRD §13.1 ngay trong Day 5 — không chờ tới M8.
- **Không bật `TRUSTPAY_PROVIDER_MODE=live` khi thiếu cổng an toàn hoặc ngân sách:** Nếu chưa xác nhận tier/data-retention/trần chi phí hoặc Live Gate `gemini-4-hydrogen` / fallback chưa đạt, giữ `TRUSTPAY_PROVIDER_MODE=mock` trên EC2 và chỉ kiểm mic/TTS nội bộ. Tuyệt đối **không** tự silent-fallback giữa các model trong lúc đo và không bật VieNeu-TTS tự động.
- **Không hồi quy M3:** Mọi thay đổi ở `draft_service.py`, `confirm_service.py`, `policy.py` và `assistant/page.tsx` phải giữ 100% pass toàn bộ bộ `38` pytest M3 và `8` Playwright E2E M3.

---

## 5. Bàn giao dự kiến sang Day 6 — M5 (Security Arena · 29/11/2026)

- **A (Cách ly Arena):** Kiểm và ký biên bản cách ly process/Compose project/network/DB/role/secret của `TrustPay-Arena/` và xác nhận image/route public hoàn toàn không có runner/adapter OFF (`VT-13`).
- **B (Replay & Báo cáo chỉ đọc):** Chỉ sau khi có biên bản cách ly được A + B phê duyệt, khóa fixture/nhãn `TrustPay-Datasets/arena-fixtures.v1.json`, chạy tối thiểu 1 cặp replay ON/OFF trên sổ cái giả độc lập, xuất & validate `arena-report.v1.json` và kiểm chứng màn hình `/arena` + `/evaluation` chỉ đọc.

# Review 2 (`UP-14`) — Báo cáo Kiểm soát Hồi quy, Upgrade Sprint & Mở khóa M5

**Trạng thái:** Hoàn tất Upgrade Sprint local (`UP-01`–`UP-04`, `UP-06`–`UP-14` cổng repo/local) trên working tree ứng viên; **`UP-05` (`[Tier B · M6–M8]`)**, rollout GHCR lên EC2 (`TRUSTPAY_PROVIDER_MODE=live`) và smoke mic/loa thật HTTPS (`M4-07`) chờ bước commit/push & triển khai của người điều hành.  
**Tài liệu gốc:** [Đặc tả Nâng cấp TrustPay](../Upgrade/README.md) · [Kế hoạch Upgrade `PLAN-M5.md`](../Upgrade/PLAN-M5.md) · [Review 1](../review1/README.md) · [Master Timeline](../../14.%20Master%20timelines.md)

---

## 1. Tóm tắt phạm vi đã hoàn thiện

1. **Dual Seed Profile & Constitutional Financial Steward (`UP-01`, `UP-03`, `UP-06`, `UP-12`):**
   - Hỗ trợ `TRUSTPAY_SEED_PROFILE` trong [config.py](../../../TrustPay-Backend/app/core/config.py) và [seed.py](../../../TrustPay-Backend/app/modules/identity/seed.py): **`STEWARD_3M2`** (**3.200.000 đ**, mặc định demo sandbox) và **`STANDARD_10M`** (**10.000.000 đ**, giữ cho `VT-05` kiểm biên `5.000.000 / 5.000.001 đ`).
   - Toàn bộ phép tính kế hoạch VND nguyên (`balanceVnd`, `reservedVnd`, `availableNowVnd`, `plannedUnpaidVnd`, `shortfallVnd`, `projectedRemainingVnd`, đối chiếu ledger PG16), so sánh hóa đơn kỳ trước (`295.000 đ` vs `320.000 đ` = `+25.000 đ` / `+8,5%`) và độ lẹm khoản chừa (`planImpact`) chạy tất định trong [steward.py](../../../TrustPay-Backend/app/modules/agent/steward.py) và [draft_service.py](../../../TrustPay-Backend/app/modules/transaction/draft_service.py).
   - Luồng mở đầu `/` đi thẳng `/assistant` sau 1 chạm tạo phiên, hiển thị `SpendingPlanCard` 4 đoạn và cảnh báo vượt kế hoạch bắt buộc tích xác nhận trước khi mở Demo PIN.
2. **Live Safe Defense, Anti-Fraud Risk Friction & Glass-Box Inspector (`UP-07`, `UP-08`):**
   - `BlockedShieldCard` ([blocked-shield-card.tsx](../../../TrustPay-Frontend/src/features/shield/blocked-shield-card.tsx)) hiển thị ngay trong luồng hội thoại khi bị chặn bảo vệ (`MERCHANT_UNVERIFIED`, `UNTRUSTED_CONTEXT`, `OVER_LIMIT`, `POLICY_DENIED`) với huy hiệu `Tác động sổ cái: 0 đ`, nút nghe TTS và liên kết 1 chạm tới `/arena`.
   - Bộ phát hiện tín hiệu rủi ro tất định [risk.py](../../../TrustPay-Backend/app/modules/agentshield/risk.py) (`URGENCY_MANIPULATION_SIGNAL`, `DUPLICATE_CONTACT_NAME`, `HIGH_AMOUNT_NEAR_LIMIT`) gắn `riskSignals[]` không override policy T2.
   - `ShieldGlassBoxDrawer` ([shield-glassbox-drawer.tsx](../../../TrustPay-Frontend/src/features/shield/shield-glassbox-drawer.tsx)) đọc `GET /api/v1/security/events?correlationId=...` (kèm `snapshotHashPrefix` và `safeMetadata` đã lọc allowlist ở [audit/service.py](../../../TrustPay-Backend/app/modules/audit/service.py)) để soi 4 trạm bảo vệ theo thời gian thực.
3. **Judge Experience, Voice & Accessibility, Network Drop Sim & Arena/Eval (`UP-02`, `UP-04`, `UP-09`, `UP-10`, `UP-11`, `UP-13`):**
   - `JudgeMissionBar` ([judge-mission-bar.tsx](../../../TrustPay-Frontend/src/features/steward/judge-mission-bar.tsx)) gồm 3 Hồi dùng thử, Demo PIN mẫu (`246810`) che mặc định `••••••` có nút mở/ẩn để bảo toàn bất biến `R1-07`, và Reset 1 chạm.
   - Checkbox phía trình duyệt `"Mô phỏng mất phản hồi mạng sau khi gửi lệnh (chỉ phía trình duyệt)"` trong hộp thoại Demo PIN gửi 1 `POST /confirm` duy nhất rồi đưa UI vào đúng quy trình khôi phục `UNKNOWN` → `GET /confirmations/status`, kết hợp câu hỏi hậu thanh toán đối chiếu đúng 1 debit.
   - Voice hỗ trợ Hold-to-Talk (`≥ 350ms`), Tap toggle và Barge-in ngắt TTS (giữ nguyên `VO-01` không auto-submit, không tự bật mic sau TTS), cùng **Chế độ Dễ đọc & Tự nghe (`Senior Accessibility Mode`)** nâng kích thước nút `≥ 48px`, tăng cỡ chữ và bật tự đọc TTS.
   - `/arena` ([arena-viewer.tsx](../../../TrustPay-Frontend/src/features/arena/arena-viewer.tsx)) bổ sung 5 KPI Cards và Side-by-Side Attack Diff Viewer (vẫn đọc artifact tĩnh `arena-report.v1.json`, Guest xem được, thiếu file hiện *Chưa có dữ liệu*); `/evaluation` ([evaluation-dashboard.tsx](../../../TrustPay-Frontend/src/features/evaluation/evaluation-dashboard.tsx)) tách 4 track benchmark.
4. **Contracts & SSOT Docs (`UP-14`):**
   - Giữ nguyên chính xác **17 public HTTP routes** trong [public-openapi.yaml](../../../TrustPay-Contracts/public-openapi.yaml) và chỉ bổ sung trường optional tương thích ngược trong `conversation-turn.v1`, `draft.v1`, `security-events.v1`.
   - Đồng bộ tài liệu SSOT: `02. BRD.md`, `07. API contracts.md`, `08. Frontend development guide.md`, `11. Testing & Evaluation Strategy.md`, `12. AI Agent Design.md`, `13. Voice Interaction Design.md`, và cập nhật `.github/workflows/ci.yml` chạy Playwright đủ cả hai hồ sơ `STANDARD_10M` và `STEWARD_3M2`.

---

## 2. Kết quả kiểm chứng thực đo trên bản ứng viên local (sau lần sửa code cuối)

| Hạng mục kiểm thử | Lệnh / phạm vi | Kết quả thực đo |
|---|---|---|
| Backend Static & Typecheck | `cd TrustPay-Backend && uv run ruff check app tests scripts && uv run mypy app tests scripts` | **PASS** — Ruff không lỗi; Mypy `0` issues trên `101` source files |
| Backend Test Suite (Arch + Unit + Contract + PG16 Integration) | `uv run pytest -v tests/architecture tests/unit tests/contract tests/integration` | **`61/61 PASSED` (42.51s)** — gồm PG16 dùng một lần (`alembic` `0003_m4_cart_items_grants`), `test_steward_and_risk.py` và `test_up_upgrade_pg.py`; provider chạy ở `mock` mode |
| Frontend Lint, Typecheck, Build & Audit | `cd TrustPay-Frontend && pnpm exec eslint . && pnpm exec tsc --noEmit && NEXT_PUBLIC_MOCK_API=false pnpm build && pnpm audit --prod` | **PASS** — `eslint` & `tsc` 0 lỗi; `next build` (`16.4.6`, `10/10` routes); `pnpm audit --prod` `No known vulnerabilities found` *(chạy trước chỉnh sửa prompt backend)* |
| Playwright E2E — Legacy `STANDARD_10M` | `m2-protected-transfer.spec.ts`, `m3-agentshield-hardening.spec.ts`, `m4-voice-and-variants.spec.ts`, `r1-review1-regressions.spec.ts` trên PG16 + FastAPI + Next.js (`chromium_headless_shell-1248`, audio stub) | **`16/16 PASSED` (35.3s)** *(chạy trước chỉnh sửa prompt backend)* |
| Playwright E2E — Upgrade `STEWARD_3M2` | `up-steward-upgrade.spec.ts` trên PG16 + FastAPI + Next.js (`MockLLMAdapter`/`MockTTSAdapter`, stub micro/Audio cho `UP-02`/`UP-13`) | **`2/2 PASSED` (3.5s)** *(chạy trước chỉnh sửa prompt backend)* |
| Upgrade Live Gate — Gemini `500-RPD` (`run_up_live_gate.py`) | Probe `thinkingConfig`, 8 ca 7-intent + 4 clip STT WebM/Opus (`Azure TTS -> ffmpeg`, không đụng model `20 RPD`) | **`gemini-3.5-flash-lite`** (`thinkingConfig` omitted): LLM **`6/8`** (`6/6` trên các lượt HTTP 200 — gồm `ACT1_TURN1_STEWARD`, `ACT2_CINEMA_UNVERIFIED`, `ACT2_CINEMA_BRANCH_B`; `2` ca còn lại gặp `503 high demand`, `p50=2883.3ms`, `p95=4841.1ms`) và STT **`2/4`** (`p50=6900.7ms`, `1` ca nghe `"Bình"` thành `"mình"`, `1` ca `503`). **`gemini-3.1-flash-lite`** (`run 1` trước khi tối ưu prompt): LLM **`0/8`** (`p50=9316.8ms`, `p95=20002.8ms`, `3` timeout `20s`, `4` HTTP `503`) → không dùng cho live demo |
| Cách ly Arena, Rollout & Validator | `check-isolation.sh`, `test-check-isolation.sh`, `test-ec2-rollout.sh`, `validate_report.py` | **PASS** — Isolation gate + harness `3/3`, rollout harness `4/4`, Arena empty baseline `OK` (`runs=0, cases=0, missingPairs=0`) |

---

## 3. Hạng mục còn chờ & giới hạn ghi nhận trung thực

1. **Triển khai Live EC2 & `M4-07` thủ công trên HTTPS:** Bản **Review 1 + Upgrade** hiện nằm trên working tree local (chưa commit/push). Sau khi commit và đẩy lên remote, cần chạy workflow build/release (bao gồm `node:22-alpine` trên GitHub Actions thay cho Docker Desktop cục bộ bị proxy timeout khi pull base image), rollout lên `https://trustpay.duckdns.org` (`TRUSTPAY_PROVIDER_MODE=live`), chạy `smoke-https.sh --verify-m4`, và kiểm mic/loa thật trên Chrome desktop + mobile.
2. **Quyết định chọn model cho Demo (`gemini-4-hydrogen`) & phương án dự phòng (`run_up_live_gate.py`):** Người điều hành chốt dùng **`gemini-4-hydrogen`** (`5 RPM / 20 RPD`) cho phiên demo chính thức. Do giới hạn `20 RPD` (`14/20` đã dùng trong ngày 25/11), không chạy tự động hay spam test lặp trên `gemini-4-hydrogen`; giữ **`gemini-3.5-flash-lite`** (`500 RPD / 15 RPM`, đã đạt `6/6` lượt HTTP 200 ở `run_up_live_gate.py` với `thinkingConfig` omitted) làm cấu hình dự phòng có kiểm soát nếu cạn quota hoặc `503`. Trước giờ demo/tại M6–M7 (khi reset RPD ngày mới), chạy bổ sung 1 lượt smoke `p0-intent-vi-v2` trên `gemini-4-hydrogen` để xác nhận đủ 3 Hồi trực tiếp. Không dùng `gemini-3.1-flash-lite` (`0/8`, nhiều timeout `20s`). Ghi nhận thêm API preview của Google có xác suất `503 high demand`, và backend đã map fail-closed đúng hợp đồng (`503 PROVIDER_UNAVAILABLE`, giữ nguyên chat/draft/ledger).
3. **Mốc M5 (`R1-14`, `R1-15`) & Tier B (`UP-05`):** Cách ly Arena M5, lượt chạy ON/OFF xuất artifact `arena-report.v1.json` đầu tiên, Usability Test (~5 người), Video 3 Hồi và Slide 10 trang vẫn thuộc kế hoạch **M5–M8** (28/11–03/12), giữ trạng thái chưa chạy và hiển thị *Chưa có dữ liệu* / *Chưa đo* trên UI cho tới khi có artifact thật.

---

## 4. Kết luận cổng Review 2

- **Đánh giá local/repo:** **ĐẠT** toàn bộ kiểm soát hồi quy Review 1 + Upgrade Tier S & Tier A (`UP-01`–`UP-04`, `UP-06`–`UP-14` phần code/test/contracts/docs), sẵn sàng cho bước commit/push, rollout EC2 và mở khóa **Chặng M5**.

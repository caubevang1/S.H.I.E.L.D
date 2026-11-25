# Báo cáo hoàn thành Review 1 (`R1-01`–`R1-13`)

- **Bản được rà soát:** `main` tại `3a4afbf`, kiểm chứng trên working tree ứng viên Review 1 (chưa tạo commit).
- **Ngày hoàn thành:** 25/11/2026 (UTC+7)
- **Phạm vi thực thi:** Toàn bộ Chặng 1 (`R1-01`–`R1-13`: P1, P2 và Regression Gate). Hai task `R1-14` và `R1-15` giữ mở theo [PLAN-M5.md](../Upgrade/PLAN-M5.md) để nghiệm thu sau **Review 2 (`UP-14`)**.
- **Kết luận cổng Upgrade Sprint:** **GO** cho mã nguồn local (đã đóng toàn bộ `R1-01`–`R1-13`, đạt `57/57` Backend PG16, `16/16` Playwright E2E, `0` lỗ hổng `pnpm audit --prod`, `3/3` isolation test và `4/4` rollout harness), kèm điều kiện chạy lại CI (`ci.yml` + `release-images.yml` cho VT-13 container Node 22) sau khi commit/push.

---

## 1. Bảng tổng hợp trạng thái từng task

| Mã task | Hạng mục | Nhóm | Trạng thái | Ghi chú & Hồ sơ chi tiết |
|---|---|---|---|---|
| `R1-01` | Giữ lượt xác nhận chưa rõ kết quả (`PENDING`/`UNKNOWN`) | P1 | **Đã hoàn tất** | Tracker & lookup key giữ xuyên draft mới/patch/cancel; E2E #13 (`8.4s`). [R1-01.md](R1-01.md) |
| `R1-02` | Dọn mic khi hủy hoặc rời luồng thu | P1 | **Đã hoàn tất** | Ràng buộc `getUserMedia` + `MediaStream` + recorder + timer 30s; dừng track trả muộn; E2E #14 (`1.1s`). [R1-02.md](R1-02.md) |
| `R1-03` | Sửa tranh chấp semaphore STT/TTS | P1 | **Đã hoàn tất** | Bỏ tầng semaphore ở route; 1 tầng permit tại adapter trong `asyncio.timeout`; PG16 + unit + E2E đạt. [R1-03.md](R1-03.md) |
| `R1-04` | Vá dependency frontend và xác minh build phát hành | P1 | **Đã hoàn tất phần code/local (còn giới hạn pull Docker local)** | Nâng `next`/`eslint-config-next` `16.4.6`, `zod` `4.6.7`; `0` prod vulnerabilities, `10/10` routes build sạch. Pull `node:22-alpine` trên Docker Desktop local timeout proxy `http.docker.internal:3128` -> xác minh container tại CI `release-images.yml`. [R1-04.md](R1-04.md) |
| `R1-05` | Sửa gate cách ly trong CI và release | P1 | **Đã hoàn tất script & workflow (chờ chạy CI remote)** | `check-isolation.sh` thoát lỗi rõ cho marker/thiếu file; `ci.yml` & `release-images.yml` kiểm VT-13 trước push; local `3/3`. [R1-05.md](R1-05.md) |
| `R1-06` | Kiểm chính artifact Arena trước khi đóng gói | P1 | **Đã hoàn tất** | Quét redaction trên JSON đã giải mã, kiểm duy nhất ID, biên metric `0 <= num <= den`, báo thiếu cặp §11.7. [R1-06.md](R1-06.md) |
| `R1-07` | Áp dụng Privacy Guardian & giảm thời gian giữ Demo PIN | P2 | **Đã hoàn tất** | Đồng bộ `sanitize_user_text` + `sanitize_slots` cho API, DB `Message`, `<pending_state>`; bỏ PIN khỏi mutation `variables`, xóa `pendingPinRef`, E2E #15 (`1.4s`). [R1-07.md](R1-07.md) |
| `R1-08` | Hỏi lại khi chưa xác định giao dịch | P2 | **Đã hoàn tất** | Tôn trọng `NEED_CLARIFICATION`, kiểm chuẩn canonical UUID `transactionRef`, giữ query gần nhất khi tường minh. [R1-08.md](R1-08.md) |
| `R1-09` | Báo đúng kết quả commit khi đối soát | P2 | **Đã hoàn tất** | Tăng `expired_count` sau `db.begin()` commit, tách SQLSTATE contention (`55P03`/`40P01`/`40001`) khỏi `error_count`, tách `would_expire_count` khi `dry_run`. [R1-09.md](R1-09.md) |
| `R1-10` | Cho khách đọc đúng kết quả Arena | P2 | **Đã hoàn tất** | Mở `/arena` & `/evaluation` cho Guest từ Welcome, phân biệt `Chưa có dữ liệu`, `0% (0/N)`, `Chưa đo`, `arena-missing-pairs-banner`, E2E #16 (`1.0s`). [R1-10.md](R1-10.md) |
| `R1-11` | Khóa đầu vào ToolGateway & nhãn đánh giá | P2 | **Đã hoàn tất** | Validate thô bằng `ConfigDict(strict=True, extra="forbid")` + `StrictUUID` trên 8 method; khóa metadata/seed/40 case Arena & `AI-CLR-13`. [R1-11.md](R1-11.md) |
| `R1-12` | Đưa script rollout về đúng runbook | P2 | **Đã hoàn tất** | Chốt giữ & nâng cấp `ec2-rollout.sh` theo §09.6–§09.7, bổ sung `Caddyfile.maintenance`, harness `4/4` ca, cập nhật docs `09`. [R1-12.md](R1-12.md) |
| `R1-13` | Chạy regression trên một bản ứng viên | Gate | **Đã hoàn tất local (chờ CI sau commit)** | `57/57` backend pytest PG16, `16/16` Playwright E2E, `check-isolation.sh`, `test-check-isolation.sh` `3/3`, `test-ec2-rollout.sh` `4/4`, `ci.yml` thêm `e2e-protected`. [R1-13.md](R1-13.md) |
| `R1-14` | Duyệt biên bản cách ly M5 | M5 | **Chưa chạy (giữ sau Review 2)** | Thực hiện sau khi đóng `UP-14` theo [PLAN-M5.md](../Upgrade/PLAN-M5.md). |
| `R1-15` | Kiểm tuyến báo cáo đầu tiên và chốt M5 | M5 | **Chưa chạy (giữ sau Review 2)** | Phụ thuộc `R1-14` và cặp replay thực đo ON/OFF sau `UP-14`. |

---

## 2. Kết quả kiểm chứng đo được

1. **Backend (`TrustPay-Backend`)**
   - `uv run ruff check app tests scripts` -> **0 lỗi**
   - `uv run mypy app tests scripts` -> **0 lỗi (`96` source files)**
   - `uv run pytest -v tests/architecture tests/unit tests/contract tests/integration` (chạy trên PG16 thực) -> **`57 passed in 42.13s`** (`47` ca nền M1–M4 + `10` ca unit/integration mới cho Review 1: single semaphore limit 1/2/timeout, `sanitize_slots`, validator redaction unicode & uniqueness, `QUERY` 5 nhánh, reconciliation dry_run/commit error/contention, `ToolGateway` strict & `AI-CLR-13` qua ranh giới tháng, default IP session quota `10` -> `429` ở lần `11`).
2. **Arena validator (`TrustPay-Arena`)**
   - `uv run --project TrustPay-Arena python TrustPay-Arena/exporter/validate_report.py TrustPay-Contracts/examples/arena-report-empty-valid.json` -> **exit `0`**.
   - Bộ unit test `test_arena_validator.py` -> pass toàn bộ trong `57 passed`.
3. **Infrastructure & Isolation (`TrustPay-Infrastructure`)**
   - `bash TrustPay-Infrastructure/scripts/check-isolation.sh` (chạy lại sau edit cuối cùng) -> `[OK] Public isolation gate passed`.
   - `bash TrustPay-Infrastructure/scripts/test-check-isolation.sh` -> **exit `0` (`3/3` ca: clean / synthetic marker / missing input)**.
   - `bash TrustPay-Infrastructure/scripts/test-ec2-rollout.sh` -> **exit `0` (`4/4` ca: `happy_path`, `fail_stop_writer`, `fail_backup_verify`, `fail_migration`)**.
4. **Frontend & E2E (`TrustPay-Frontend`, chạy sau lần sửa cuối cùng tại `TrustPay-Frontend/`)**
   - `pnpm exec eslint .` -> **0 lỗi**.
   - `pnpm exec tsc --noEmit` -> **0 lỗi**.
   - `NEXT_PUBLIC_MOCK_API=false pnpm build` -> **thành công (`Next.js 16.4.6 (Turbopack)`, `10/10` routes)**.
   - `pnpm audit --prod` -> **`No known vulnerabilities found` (`0` lỗ hổng)**.
   - Playwright E2E (`e2e/*.spec.ts` chạy qua `run_r1_e2e.py` trên PG16 + FastAPI + Next prod server) -> **`16 passed (37.5s)`** (`12` ca M2/M3/M4 + `4` ca `R1-01`, `R1-02`, `R1-07 FE`, `R1-10`).

---

## 3. Danh sách tệp đã sửa / tạo trong Review 1

### Mã nguồn & Kiểm thử Backend / Datasets / Arena
- [app/api/v1/voice.py](../../../TrustPay-Backend/app/api/v1/voice.py)
- [app/modules/agent/providers/gemini.py](../../../TrustPay-Backend/app/modules/agent/providers/gemini.py)
- [app/modules/speech/providers/gemini_stt.py](../../../TrustPay-Backend/app/modules/speech/providers/gemini_stt.py)
- [app/modules/speech/providers/azure_tts.py](../../../TrustPay-Backend/app/modules/speech/providers/azure_tts.py)
- [app/modules/agentshield/guardian.py](../../../TrustPay-Backend/app/modules/agentshield/guardian.py)
- [app/modules/conversation/service.py](../../../TrustPay-Backend/app/modules/conversation/service.py)
- [app/modules/agent/nodes.py](../../../TrustPay-Backend/app/modules/agent/nodes.py)
- [app/modules/agent/providers/mock.py](../../../TrustPay-Backend/app/modules/agent/providers/mock.py)
- [app/modules/transaction/reconciliation.py](../../../TrustPay-Backend/app/modules/transaction/reconciliation.py)
- [app/modules/agentshield/gateway.py](../../../TrustPay-Backend/app/modules/agentshield/gateway.py)
- [tests/unit/test_live_adapters.py](../../../TrustPay-Backend/tests/unit/test_live_adapters.py)
- [tests/unit/test_privacy_guardian.py](../../../TrustPay-Backend/tests/unit/test_privacy_guardian.py)
- [tests/unit/test_arena_validator.py](../../../TrustPay-Backend/tests/unit/test_arena_validator.py)
- [tests/contract/test_datasets.py](../../../TrustPay-Backend/tests/contract/test_datasets.py)
- [tests/integration/test_r1_review1_regressions_pg.py](../../../TrustPay-Backend/tests/integration/test_r1_review1_regressions_pg.py)
- [TrustPay-Datasets/arena-fixtures.v1.json](../../../TrustPay-Datasets/arena-fixtures.v1.json)
- [TrustPay-Datasets/ai-vietnamese-eval.v1.json](../../../TrustPay-Datasets/ai-vietnamese-eval.v1.json)
- [TrustPay-Arena/exporter/validate_report.py](../../../TrustPay-Arena/exporter/validate_report.py)

### Frontend & E2E
- [TrustPay-Frontend/package.json](../../../TrustPay-Frontend/package.json)
- [TrustPay-Frontend/pnpm-lock.yaml](../../../TrustPay-Frontend/pnpm-lock.yaml)
- [TrustPay-Frontend/src/app/(workspace)/assistant/page.tsx](../../../TrustPay-Frontend/src/app/%28workspace%29/assistant/page.tsx)
- [TrustPay-Frontend/src/components/layout/workspace-shell.tsx](../../../TrustPay-Frontend/src/components/layout/workspace-shell.tsx)
- [TrustPay-Frontend/src/features/arena/arena-viewer.tsx](../../../TrustPay-Frontend/src/features/arena/arena-viewer.tsx)
- [TrustPay-Frontend/e2e/r1-review1-regressions.spec.ts](../../../TrustPay-Frontend/e2e/r1-review1-regressions.spec.ts)

### Infrastructure & CI/CD
- [TrustPay-Infrastructure/scripts/check-isolation.sh](../../../TrustPay-Infrastructure/scripts/check-isolation.sh)
- [TrustPay-Infrastructure/scripts/test-check-isolation.sh](../../../TrustPay-Infrastructure/scripts/test-check-isolation.sh)
- [TrustPay-Infrastructure/Caddyfile.maintenance](../../../TrustPay-Infrastructure/Caddyfile.maintenance)
- [TrustPay-Infrastructure/scripts/ec2-rollout.sh](../../../TrustPay-Infrastructure/scripts/ec2-rollout.sh)
- [TrustPay-Infrastructure/scripts/test-ec2-rollout.sh](../../../TrustPay-Infrastructure/scripts/test-ec2-rollout.sh)
- [.github/workflows/ci.yml](../../../.github/workflows/ci.yml)
- [.github/workflows/release-images.yml](../../../.github/workflows/release-images.yml)

### Tài liệu & Nhật ký
- [TrustPay-Docs/09. Deployment infrastructure.md](../../09.%20Deployment%20infrastructure.md#L112-L114)
- [TrustPay-Docs/work/review1/R1-01.md](R1-01.md) .. [R1-13.md](R1-13.md)
- [TrustPay-Docs/work/review1/README.md](README.md)
- [TrustPay-Docs/work/README.md](../README.md)
- [TrustPay-Docs/work/review1/report.md](report.md)

---

## 4. Giới hạn còn lại & Việc tiếp theo

1. **Docker `node:22-alpine` trên máy trạm (`R1-04`):** Docker Desktop local (`29.5.3`) timeout khi kéo base image `node:22-alpine` qua proxy `http.docker.internal:3128` / `hubproxy.docker.internal:5555`, nên candidate image Node 22 + kiểm VT-13 container sẽ chạy trên GitHub Actions (`.github/workflows/release-images.yml`) ngay khi push.
2. **Xác nhận trên runner CI & Commit ứng viên (`R1-05`, `R1-13`):** Cần commit (lưu ý không stage các tệp trong `.gitignore`) và push để thu log run thật từ `ci.yml` (`e2e-protected`) và `release-images.yml`.
3. **Chuyển tiếp sang Upgrade Sprint & Review 2:** Tiếp tục thực hiện `UP-01`–`UP-13` theo [PLAN-M5.md](../Upgrade/PLAN-M5.md), sau đó đóng `UP-14` rồi mới quay lại `R1-14` và `R1-15`.

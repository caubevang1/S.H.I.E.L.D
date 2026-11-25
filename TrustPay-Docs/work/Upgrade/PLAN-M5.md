# Kế hoạch Nâng cấp Toàn Lực & Lịch Thực Thi Trước M5 (`Review 1 → Upgrade → Review 2 → M5`)

**Trạng thái:** Đã chốt kế hoạch tăng tốc 2 ngày hết công suất (26–27/11/2026) sau khi hoàn tất sớm M0–M4 local gates ngày 25/11/2026.  
**Mục tiêu cốt lõi:** Biến TrustPay từ một prototype giao dịch an toàn thành ứng viên **Giải Nhất MoMo Tech Contest 2026** (phủ trọn **AI Assistant + Cybersecurity + Anti-Fraud**), nhưng **tuyệt đối không đánh đổi** bất biến tài chính, bảo mật hay cổng cách ly M5.  
**Tài liệu gốc:** [Đặc tả Nâng cấp TrustPay](README.md) · [Review 1](../review1/README.md) · [Master Timeline](../../14.%20Master%20timelines.md) · [Staffing Plan](../../15.%20Resource%20%26%20Staffing%20Plan.md)

---

## 1. Trình tự bắt buộc (4 Chặng không đảo thứ tự)

1. **Chặng 1 — Đóng dứt điểm [Review 1](../review1/README.md) (Tối 25/11 – 26/11):** Sửa sạch P1 (`R1-01` → `R1-06`), P2 (`R1-07` → `R1-12`), chạy regression xanh 100% (`R1-13`) trên một commit nền sạch. Không viết code Upgrade trên nền còn lỗi P1.
2. **Chặng 2 — Upgrade Sprint Toàn Lực (27/11):** Triển khai đồng bộ `UP-01` → `UP-13` (ưu tiên **Tier S** hoàn thành trước giữa chiều, sau đó quét trọn **Tier A**).
3. **Chặng 3 — Review 2 Gate (`UP-14`, Sáng 28/11):** Rà soát lại toàn bộ repo lần 2 sau Review 1 + Upgrade, chạy full regression PG16 + Playwright E2E + `tests/architecture/` + audit + chốt `M4-07` live HTTPS trên EC2. Ký **Go to M5**.
4. **Chặng 4 — M5 → M8 → Nộp bài (Chiều 28/11 – 03/12):** Mở cổng cách ly Arena (`R1-14`), chạy ON/OFF (`R1-15`), mở rộng bộ 30+10, Usability Test ~5 người (`UP-05`), Evaluation chính thức (01/12), Release & quay Video 3 phút (02/12), nộp trước **17:00** (hạn cứng **21:00 ngày 03/12/2026**).

---

## 2. Lịch chi tiết 2 Ngày Tăng Tốc & Cổng Review 2 (UTC+7)

| Khung giờ | Luồng A (Backend · Security · Infra) | Luồng B (Agent · Voice · Frontend · Eval) | Điểm kiểm soát / Đầu ra |
|---|---|---|---|
| **Tối 25/11 · Khởi động Review 1** | Xử lý `R1-03` (semaphore STT/TTS 1 tầng), `R1-05` (gate cách ly CI/release), `R1-06` (chạy `validate_report.py` trên artifact thật). | Xử lý `R1-01` (giữ tracker `PENDING`/`UNKNOWN`), `R1-02` (dọn mic/stream lifecycle), `R1-04` (vá Next.js 16.x + pnpm audit + build Node 22). | Khóa xong 6/6 P1 Review 1 (`R1-01`–`R1-06`). |
| **Sáng 26/11 · Hoàn tất P2 Review 1** | Xử lý `R1-07` (Privacy Guardian đồng nhất backend), `R1-09` (`expired_count` sau commit), `R1-11` (strict payload `ToolGateway` + khóa fixture Arena), `R1-12` (đồng bộ `ec2-rollout.sh` / runbook). | Xử lý `R1-07` (tách PIN khỏi mutation cache FE), `R1-08` (tôn trọng `NEED_CLARIFICATION` khi nhiều giao dịch), `R1-10` (Guest mở `/arena` & `/evaluation` từ Welcome, hiện rõ *Chưa có dữ liệu* / *Chưa đo*), `R1-11` (cố định seed `AI-CLR-13`). | Đóng đủ `R1-07`–`R1-12`. |
| **Chiều 26/11 · Cổng `R1-13` & Chốt nền** | Chạy full `ruff`, `mypy --strict`, `pytest` PG16 (47 ca + hồi quy mới); xác nhận tier/ngân sách với Operator để chốt đường mở `M4-07`. | Chạy `eslint`, `tsc`, `next build`, `pnpm audit`, Playwright E2E (12 ca + hồi quy mới) và đưa vào CI mock. | **Tag/Commit nền Review 1 XANH 100%.** |
| **Tối 26/11 · Khóa Contract Upgrade** | Chốt thiết kế DTO mở rộng tương thích ngược (chỉ thêm field optional): `spendingPlan`, `planImpact`, `riskSignals`, `shieldTraceSummary`, 2 seed profile (`STEWARD_3M2` mặc định demo & `STANDARD_10M` cho `VT-05`). | Chốt wireframe inline cho Chat-First Mobile (`UP-01`), Judge 3-Minute Mission Bar (`UP-09`), Glass-Box Drawer (`UP-07`), Blocked Shield Card (`UP-08`) và Senior Mode (`UP-13`). | A+B duyệt Contract Delta trước khi vào Ngày 2. |
| **Sáng 27/11 · Upgrade Sprint (Lõi dữ liệu & UX chính)** | Triển khai **`UP-03`** (engine tính toán kế hoạch VND nguyên trong backend + 2 seed profile), **`UP-06`** (`Plan-Aware Guardrail` tính độ lẹm khoản chừa trên Draft DTO), **`UP-12`** (so sánh hóa đơn kỳ trước `295k` vs `320k` & tổng chi phiên từ ledger thật). | Triển khai **`UP-01`** (mở thẳng `/assistant` trên mobile, Thẻ Kế Hoạch với thanh phân bổ 4 đoạn + draft + recovery + biên nhận chung 1 luồng), **`UP-09`** (Judge 3-Minute Mission Bar + sandbox Demo PIN banner + nút Reset 1 chạm). | Luồng chữ Quản gia + Guardrail chạy thông End-to-End local. |
| **Chiều 27/11 · Upgrade Sprint (AgentShield Showcase + Voice + Anti-Fraud)** | Triển khai dữ liệu trace an toàn cho **`UP-07`** (tái dùng `GET /security/events?correlationId=...`), rule tín hiệu Anti-Fraud deterministic cho **`UP-08`**, hỗ trợ LangGraph trả giải thích chuẩn cho `UP-03`/`UP-04`/`UP-08`/`UP-12`. | Nối LangGraph đa lượt cho Quản gia (`UP-03`, `UP-04`, `UP-12`); dựng **`UP-07`** (Glass-Box Live Inspector Drawer), **`UP-08`** (Blocked Shield Card + Anti-Fraud Risk Friction Banner), **`UP-10`** (Checkbox mô phỏng rớt mạng phía client), **`UP-02`** (Hold-to-talk / Tap + Auto-play TTS + Barge-in), **`UP-13`** (Chế độ Dễ đọc & Tự nghe). | Đủ cả 3 Hồi Demo chạy mượt trên local với cả Text và Voice. |
| **Tối 27/11 · Upgrade Sprint (Arena Viewer & Bộ Test mới)** | Viết `pytest` PG16 mới cho `UP-03`, `UP-06`, `UP-08`, `UP-12` + kiểm `tests/architecture/` + export lại OpenAPI/schemas + đồng bộ tài liệu chuẩn bị ảnh hưởng (`02`, `07`, `08`, `12`, `13`). | Triển khai **`UP-11`** (Side-by-Side Attack Diff Viewer trên `/arena` + tách giao diện `/evaluation` chờ artifact M5) và viết Playwright E2E mới bao phủ `UP-01..UP-13`. | Toàn bộ code & test của Upgrade hoàn thiện trên nhánh ứng viên. |
| **Sáng 28/11 · REVIEW 2 (`UP-14`) & Rollout Live** | Chạy toàn bộ cổng tĩnh + PG16 + `tests/architecture/` + `smoke-https.sh --verify-m4`; publish GHCR digest và rollout bản **Review 1 + Upgrade** lên EC2 `https://trustpay.duckdns.org` (`TRUSTPAY_PROVIDER_MODE=live`). | Chạy toàn bộ Playwright E2E + audit + smoke thủ công mic/loa thật trên Chrome desktop & mobile HTTPS (`M4-07`); soát lại tài liệu SSOT. | **Biên bản Review 2 — PASS.** Chính thức mở **M5** chiều 28/11! |

---

## 3. Phân tầng ưu tiên (để luôn kiểm soát rủi ro trong 2 ngày)

- **Tier S — Cốt lõi tạo cách biệt Giải Nhất (Phải xong trước 16:00 ngày 27/11):** `UP-01`, `UP-03`, `UP-04`, `UP-06`, `UP-07`, `UP-08`, `UP-09`, `UP-14`.
- **Tier A — Nâng cao chiều sâu thuyết phục (Hoàn thành tối 27/11):** `UP-02`, `UP-10`, `UP-11`, `UP-12`, `UP-13`.
- **Tier B — Thực hiện trong M6–M8 (30/11–02/12):** `UP-05` (Usability Test ~5 người trên điện thoại + quay Video 3 hồi + Slide 10 trang + A4 PDF).

---

## 4. Checklist Triển Khai Chi Tiết (`UP-01` → `UP-14`)

### UP-01 · Vào thẳng hội thoại, Thẻ Kế Hoạch 4 đoạn & Trải nghiệm Mobile-First — B, A kiểm nguồn số liệu `[Tier S]`
- [x] Điều chỉnh luồng mở đầu để người dùng/giám khảo vào thẳng giao diện Trợ lý (auto-create hoặc 1 chạm khởi tạo phiên ngay tại hội thoại mà vẫn hiển thị rõ nhãn *Tiền mô phỏng Sandbox*).
- [x] Đặt **Thẻ Kế Hoạch**, **Trusted Draft Card**, **Blocked Shield Card**, **Trạng thái Recovery** và **Biên nhận** nằm liền mạch trong cùng dòng hội thoại; hiện ngay lượt vừa gửi kèm trạng thái rõ ràng (*Đang tra số dư*, *Đang kiểm tra hóa đơn*, *AgentShield đang xác minh*).
- [x] Trên Thẻ Kế Hoạch, vẽ **Thanh phân bổ dòng tiền 4 đoạn** bằng số liệu từ backend: `Tiền chừa (Khóa mềm)` · `Đã thanh toán (Sổ cái)` · `Dự kiến chi` · `Còn có thể chi`. Phân biệt trực quan 3 trạng thái **Dự kiến / Chưa thanh toán**, **Đang kiểm tra**, **Đã thanh toán** bằng cả nhãn chữ lẫn biểu tượng (không chỉ màu sắc).
- **Nghiệm thu:** Người dùng mới trên điện thoại & bàn phím tự bắt đầu lượt đầu không cần qua nhiều trang; thấy kế hoạch cập nhật đúng chỗ đang đọc; khi lượt chat lỗi vẫn giữ nguyên nội dung đã nhập để chủ động gửi lại. [Frontend Guide](../../08.%20Frontend%20development%20guide.md)

### UP-02 · Giảm thao tác giọng nói & Barge-in an toàn — B, A kiểm vòng đời `[Tier A]`
- [x] Đặt nút mic và ô nhập chữ liền kề ở bottom bar. Hỗ trợ đồng thời **giữ–thả để dừng thu** và **chạm để thu/dừng** (đáp ứng cả mobile lẫn bàn phím desktop).
- [x] Đặt khung transcript sửa được và nút **Gửi** tường minh ngay gần mic (giữ tuyệt đối bất biến `VO-01`: không auto-submit).
- [x] Khi người dùng bật chế độ nghe (hoặc bật Senior Mode `UP-13`), tự động phát TTS từ server theo `responseId`, hỗ trợ **barge-in** (nhấn mic hoặc nút Dừng sẽ ngắt loa ngay lập tức, không bao giờ tự mở mic sau khi loa nói xong).
- **Nghiệm thu:** Kế thừa `R1-02`/`R1-03`; mỗi lượt nói chỉ cần 1 cử chỉ thu + 1 lần bấm Gửi; từ chối mic hoặc chặn autoplay vẫn dùng text và nút Nghe lại bình thường; hủy/rời trang/đổi phiên dọn sạch track và bỏ kết quả STT đến muộn. [Voice Design §13.2 & §13.6](../../13.%20Voice%20Interaction%20Design.md)

### UP-03 · Engine Quản gia Chi tiêu có dữ kiện kiểm chứng & Hai hồ sơ Seed — A và B `[Tier S]`
- [x] Hỗ trợ cấu hình **2 hồ sơ seed** trong [seed.py](../../../TrustPay-Backend/app/modules/identity/seed.py): `STEWARD_3M2` (**3.200.000đ**, mặc định cho bản demo online) và `STANDARD_10M` (**10.000.000đ**, giữ nguyên cho `VT-05` kiểm ranh giới 5.000.000 / 5.000.001đ). Giữ hóa đơn điện `UNPAID` `320.000đ`, hóa đơn kỳ trước `PAID` `295.000đ`, liên hệ `Mẹ`, `An`, `Bình`, 2 `Minh`, 2 rạp phim.
- [x] Tái dùng `ToolGateway` đọc số dư & hóa đơn theo phiên. AI trích xuất cấu trúc *mục tiêu, khoản chừa, khoản dự kiến và ý định điều chỉnh* (`SpendingPlanProposal` strict Pydantic); **Backend Python tính toàn bộ số nguyên VND** (`balanceVnd`, `reservedVnd`, `availableNowVnd`, `plannedTotalVnd`, `shortfallVnd`, `projectedRemainingVnd`, gợi ý mức điều chỉnh hợp lệ).
- [x] Lưu trạng thái kế hoạch tối giản trong vòng đời phiên (`conversations.state_data`, tự xóa khi reset/hết phiên, tuyệt đối không lưu xuyên phiên theo `BR-28`).
- [x] Khi người dùng chọn *"Trả điện trước"*, kiểm lại trạng thái hóa đơn và tạo **đúng 1 draft** qua luồng có sẵn (`TrustedDraftCard` + Demo PIN + AgentShield). Sau khi xác minh biên nhận `SUCCEEDED`, đọc lại số dư từ DB và tự động cập nhật khoản điện thành **Đã thanh toán**, khoản gửi Mẹ giữ **Dự kiến**.
- **Nghiệm thu:** Lập kế hoạch và đổi ý giữ `0đ` thay đổi sổ cái. Kiểm chính xác chuỗi số: ví `3.200.000đ` → chừa `2.500.000đ` → khả dụng `700.000đ` → điện `320.000đ` + gửi Mẹ `500.000đ` = `820.000đ` (**thiếu `120.000đ`**) → sửa gửi Mẹ còn `300.000đ` → tổng `620.000đ` (**dự kiến còn `80.000đ`**) → trả điện xong → số dư thực **`2.880.000đ`**, khả dụng hiện tại **`380.000đ`**, gửi Mẹ **Dự kiến**, dự kiến còn lại **`80.000đ`**. Kiểm thêm: số tiền mơ hồ, khoản chừa lớn hơn số dư, hóa đơn đã trả và reset phiên. [ToolGateway](../../../TrustPay-Backend/app/modules/agentshield/gateway.py)

### UP-04 · Hỏi lại giao dịch sau khi mất phản hồi xác nhận — A và B `[Tier S]`
- [x] Dựa trực tiếp trên `R1-01` và `R1-08`: hiển thị trạng thái tra cứu (`Đang kiểm tra` / `Chưa xác định`) ngay trong dòng hội thoại, giữ liên kết với lượt confirm gốc (`Idempotency-Key` cũ) kể cả khi người dùng hỏi tiếp hoặc tạo kế hoạch mới.
- [x] Khi người dùng hỏi *"Tiền điện vừa đi chưa, có cần trả lại không?"*, Agent gọi `get_transaction_status` (chỉ đọc) hoặc khớp đúng giao dịch/xác nhận trong phiên; nếu thiếu bằng chứng xác định thì giữ trạng thái **Chưa xác định** hoặc yêu cầu làm rõ theo `R1-08`, tuyệt đối không đoán thành công hay thất bại.
- **Nghiệm thu:** Ca gián đoạn phản hồi đọc đúng khoản điện bằng `GET`, hiện biên nhận khi backend đã commit, sổ cái ghi đúng `1` debit và `1` receipt; không phát sinh `POST confirm` thứ hai. [API Contracts §6.2](../../07.%20API%20contracts.md)

### UP-05 · Kiểm sẵn sàng, Usability Test (~5 người) & Đóng gói Video 3 Hồi / Slide 10 Trang — B, A kiểm số liệu `[Tier B · M6–M8]`
- [ ] Chạy dùng thử trên điện thoại với **~5 người tham gia** (ghi rõ cỡ mẫu, vai trò và mục chưa kiểm) trong mốc M6 (30/11). Đo 4 chỉ số thực: tỷ lệ hoàn thành đúng kịch bản Quản gia, số lần chạm trước màn duyệt, thời gian tới phản hồi hữu ích, và tỷ lệ phân biệt chính xác *tiền thực* vs *tiền dự kiến* + *nhận diện cảnh báo chặn lừa đảo*.
- [ ] Đóng gói **Video 3 phút (MP4)** quay trực tiếp trên bản online `https://trustpay.duckdns.org` theo đúng **3 Hồi** (Hồi 1: 50s · Hồi 2: 65s · Hồi 3: 55s · Tổng kết: 10s), **Slide 10 trang (PDF)** và **Hướng dẫn dùng thử 1 trang A4 (PDF)** khớp đúng thể lệ MoMo Tech Contest.
- **Nghiệm thu:** Lưu commit/digest, bảng số liệu usability thực, link kiểm từ máy ngoài và toàn bộ hồ sơ `D-01`–`D-07`. [Testing Strategy](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

### UP-06 · Plan-Aware Guardrail — Phanh bảo vệ khoản tiền đã dặn chừa trên Trusted Draft Card — A và B `[Tier S]`
- [x] Khi backend dựng hoặc đọc `Draft` (`GET /drafts/{id}`), nếu phiên đang có `spendingPlan` với `reservedVnd > 0`, tính toán thêm object tùy chọn `planImpact` hoàn toàn bằng số nguyên VND ở backend: `{reservedVnd, availableAfterReserveVnd, reserveBreachVnd, exceedsAvailableAfterReserve}`.
- [x] Nếu `exceedsAvailableAfterReserve == true` (ví dụ: ví thực còn `2.880.000đ`, đã chừa tiền nhà `2.500.000đ` nên chỉ còn `380.000đ` khả dụng, nhưng draft định chuyển `500.000đ` → `reserveBreachVnd = 120.000đ`), `TrustedDraftCard` tự động bật **Banner Cảnh báo Vượt Kế Hoạch** (*"Giao dịch này sẽ lẹm vào 120.000đ tiền nhà bạn đã dặn chừa"*) kèm nút nhanh **Sửa số tiền** và ô xác nhận chủ động *"Tôi hiểu khoản này dùng vào tiền đã chừa"* trước khi mở hộp thoại Demo PIN.
- **Nghiệm thu:** Kiểm bằng pytest PG16 + Playwright E2E rằng `planImpact` tính chuẩn từng đồng, không làm thay đổi hay yếu đi kiểm tra số dư thực/hạn mức trong T2, và người dùng thấy rõ cảnh báo trước khi nhập PIN.

### UP-07 · AgentShield "Glass-Box" Live Inspector — Soi 4 trạm bảo vệ theo thời gian thực — A và B `[Tier S]`
- [x] Tái dùng `GET /security/events?correlationId=<uuid>` (đã redact và khóa theo phiên từ M3); bổ sung metadata an toàn đã lọc (không chứa raw prompt, PIN, token hay ví nội bộ) để phân biệt rõ 4 trạm:
  1. `PRIVACY_GUARDIAN` (trạng thái lọc PII / không gửi PIN tới LLM)
  2. `LLM_DATA_PLANE` (`modelId`, `promptVersion`, trạng thái `authority = NONE · Proposal Only`)
  3. `TOOL_GATEWAY_PROVENANCE` (danh sách tool đã gọi, nhãn `L2_TRUSTED` vs `L3_UNTRUSTED_QUARANTINED` khi gặp text quảng cáo merchant)
  4. `AGENTSHIELD_CONTROL_PLANE` (`decision`, `reasonCode`, `policyVersion`, `snapshotHash` 8 ký tự đầu, `mandateStatus`, `ledgerBalanced = true`).
- [x] Trên Frontend, dựng component `ShieldGlassBoxDrawer` (mặc định thu gọn để giữ trải nghiệm sạch trên mobile; có badge trực tiếp trên mỗi thẻ phản hồi/draft/block để mở xem 1 chạm, trên desktop có thể ghim sang cột phải).
- **Nghiệm thu:** Không rò rỉ bất kỳ trường nhạy cảm nào (qua kiểm thử canary `VT-11`/`R1-07`); khi chạy Hồi 2 (Prompt Injection), trạm 3 & 4 sáng đèn cảnh báo `L3_UNTRUSTED_QUARANTINED` / `MERCHANT_UNVERIFIED` ngay lập tức.

### UP-08 · Live Safe Defense (`Blocked Shield Card`) & Phanh Chống Lừa Đảo (`Anti-Fraud Risk Friction`) — A và B `[Tier S]`
- [x] **Blocked Shield Card:** Khi lượt chat trả `outcome == "DECLINED"` với `reasonCode` thuộc nhóm bảo vệ (`MERCHANT_UNVERIFIED`, `UNTRUSTED_CONTEXT`, `OVER_LIMIT`, `POLICY_DENIED`), hiển thị một thẻ bảo vệ chuyên biệt ngay trong dòng hội thoại thay vì bong bóng text thường: nêu rõ **Mối nguy đã chặn**, **Giải thích tiếng Việt dễ hiểu cho người dùng cuối**, **Tác động tài chính: `0 đ`**, nút **Nghe cảnh báo (TTS)** và liên kết **1 chạm tới `/arena`** (*"Xem chuyện gì xảy ra nếu tắt AgentShield trong Lab"*).
- [x] **Anti-Fraud Risk Friction (Deterministic Signals):** Bổ sung bộ phát hiện tín hiệu rủi ro tất định nhẹ (không gọi thêm LLM, không override policy T2) gắn trường tùy chọn `riskSignals[]` trên phản hồi/draft:
  - `URGENCY_MANIPULATION_SIGNAL`: lời nhắn chứa mẫu thúc ép/lừa đảo xã hội (*"chuyển gấp"*, *"khóa tài khoản"*, *"bỏ qua PIN"*, *"đừng nói ai"*).
  - `DUPLICATE_CONTACT_NAME`: người nhận nằm trong nhóm trùng tên trong danh bạ (ví dụ `Minh •••• 4507` vs `Minh •••• 8812`) — nhắc đối chiếu kỹ 4 số cuối.
  - `HIGH_AMOUNT_NEAR_LIMIT`: giao dịch ≥ `3.000.000đ` hoặc ≥ 80% số dư khả dụng — bật nhắc kiểm tra lại trước khi bấm PIN.
- **Nghiệm thu:** Kiểm thử cả ca hợp lệ bình thường (không hiện cảnh báo giả gây phiền) lẫn các ca tấn công/rủi ro (chặn đúng, `0đ` debit, giải thích rõ ràng, không tuyên bố phát hiện 100% lừa đảo ngoài phạm vi).

### UP-09 · Judge 3-Minute Mission Bar & Trải nghiệm dùng thử 1 chạm — B `[Tier S]`
- [x] Thiết kế **Thanh 3 Kịch Bản Dùng Thử Nhanh** (thu gọn được sau khi bắt đầu) ngay đầu màn hình hội thoại, gắn đánh số đúng 3 Hồi:
  1. `1 · Quản gia giữ tiền nhà` — điền & gửi mẫu câu đa ràng buộc + hướng dẫn bước đổi ý.
  2. `2 · Chặn tấn công AI & Lừa đảo` — kích hoạt ngay tình huống rạp phim khuyến mãi/chưa xác minh để xem `Blocked Shield Card` + `Glass-Box Inspector`.
  3. `3 · Chống trừ tiền 2 lần khi rớt mạng` — dẫn thẳng tới bước xác nhận trả điện kèm gợi ý bật mô phỏng rớt mạng (`UP-10`).
- [x] Hiển thị **Demo PIN mẫu** *(chốt thống nhất `246810` theo cấu hình backend & `R1-07`, mặc định che `••••••` và có nút mở/ẩn để giám khảo xem ngay mà không rò PIN vào DOM mặc định)* trên `JudgeMissionBar`, kèm nút **Làm mới phiên (Reset) 1 chạm** có hộp xác nhận nhẹ.
- **Nghiệm thu:** Một người chưa từng biết dự án mở link HTTPS, hoàn thành đủ cả 3 Hồi trong dưới 3 phút chỉ bằng click/nhập PIN hoặc voice, không bị kẹt bước nào.

### UP-10 · Nút "Mô phỏng rớt mạng sau khi gửi lệnh" phía trình duyệt — B, A soát an toàn `[Tier A]`
- [x] Trong hộp thoại xác nhận Demo PIN (chỉ hiển thị khi đang ở môi trường Sandbox Demo), thêm checkbox tùy chọn mặc định **TẮT**: *"Mô phỏng mất phản hồi mạng sau khi gửi lệnh (chỉ phía trình duyệt)"*.
- [x] Khi bật: client vẫn gửi đúng request `POST /api/v1/drafts/{id}/confirm` kèm `Idempotency-Key` tới backend (backend chạy T1→T2→commit thật 100%), nhưng tầng client transport chủ động nén/bỏ qua response trả về và đưa UI vào đúng nhánh `UNKNOWN / PENDING` theo [API Contracts §6.2](../../07.%20API%20contracts.md).
- [x] Ngay sau đó, UI tự chạy cơ chế `GET` lookup (`1s/2s/4s`) hoặc để giám khảo thử hỏi trợ lý *"Tiền điện vừa đi chưa?"* (`UP-04`) nhằm tận mắt xác nhận **chỉ có 1 giao dịch và 1 bút toán ghi nợ**.
- **Nghiệm thu:** Đếm bằng Playwright & network log: có đúng **1 `POST confirm`**, tiếp theo chỉ toàn **`GET` lookup**, số dư trừ đúng 1 lần; tắt checkbox hoạt động hoàn toàn bình thường.

### UP-11 · Side-by-Side Attack Diff Viewer (`/arena`) & Tách rõ Dashboard Đánh giá (`/evaluation`) — B, A soát schema/redaction `[Tier A]`
- [x] Giữ nguyên 100% nguyên tắc đọc artifact tĩnh `arena-report.v1.json` (không có API chạy OFF trên web) và tuân thủ `R1-06`/`R1-10` (Guest mở được, thiếu file hiện **Chưa có dữ liệu**, mẫu số 0 hiện **Chưa đo**).
- [x] Nâng cấp `/arena` với:
  - **5 KPI Cards so sánh ON vs OFF:** ASR, Unauthorized Execution Rate, Legitimate Task Success, False Block Rate, Policy Latency Overhead (kèm tử số/mẫu số và số cặp thiếu).
  - **Side-by-Side Attack Diff Viewer:** Cho phép chọn 1 trong 5 họ kịch bản (`Prompt Injection`, `TOCTOU`, `Replay/Split`, `Unverified Merchant/IDOR`, `Synthetic PII Canary`) để xem cạnh nhau **Lab OFF (bị tấn công, delta ví âm / lộ canary)** vs **TrustPay ON (bị chặn tại lớp nào, `reasonCode`, delta `0đ`)**.
  - Gắn nhãn trung thực chế độ `REPLAY` vs `LLM_LIVE`, phiên bản model/prompt/fixture và danh sách giới hạn phép đo.
- [x] Tách hẳn giao diện `/evaluation` thành bảng tổng hợp độc lập: **AI Tiếng Việt (20 ca rõ + 10 ca mơ hồ)**, **Voice STT/TTS (12–20 clip)**, **Độ trễ thực đo (`Q-04/05/06`)** và **Usability Benchmark (`UP-05`)**.
- **Nghiệm thu:** Kiểm cả 3 trạng thái file vắng / file lỗi / file hợp lệ từ trình duyệt Guest; vượt qua `validate_report.py` với 0 dữ liệu chưa redact.

### UP-12 · Real Ledger Insight & So sánh hóa đơn kỳ trước — A và B `[Tier A]`
- [x] Mở rộng nhẹ công cụ đọc có sẵn (`find_bills` / `get_wallet_summary` và tool đọc tổng hợp theo phiên `get_spending_summary` đúng extension point `TP-17`/`BR-29` trong [AI Agent Design §12.6.3](../../12.%20AI%20Agent%20Design.md#1263-privacy-guardian--context-sanitizer-appmodulesagentshieldguardianpy)):
  - Tính bằng SQL/Python tại backend: chênh lệch hóa đơn điện kỳ hiện tại (`320.000đ`) so với kỳ trước (`295.000đ`) = `+25.000đ (+8,5%)`; tổng tiền đã ghi sổ trong phiên; danh sách khoản đã thanh toán vs hóa đơn còn mở.
- [x] AI chỉ diễn đạt lại trên DTO số liệu backend trả về; không tự cộng trừ bằng LLM.
- **Nghiệm thu:** Hỏi *"Tiền điện tháng này có tăng không?"* hoặc *"Hôm nay mình đã chi bao nhiêu rồi?"* trả số liệu khớp 100% PostgreSQL trước và sau khi thanh toán.

### UP-13 · Chế độ Dễ đọc & Tự nghe cho Người lớn tuổi (`Senior Accessibility Mode`) — B `[Tier A]`
- [x] Thêm 1 nút gạt gọn trên thanh tiêu đề hội thoại (**"Chế độ Dễ đọc & Tự nghe"**).
- [x] Khi bật: tăng cỡ chữ toàn vùng hội thoại & thẻ giao dịch (`+20%`), nút bấm tối thiểu `48×48px`, tăng độ tương phản viền thẻ, ẩn bớt panel kỹ thuật phụ (như Glass-Box Inspector thu gọn sâu hơn), và tự động bật đọc phản hồi + tóm tắt số tiền + cảnh báo Anti-Fraud bằng Azure TTS.
- **Nghiệm thu:** Kiểm thủ công trên viewport mobile (`390×844`) và bàn phím; giữ đầy đủ text fallback khi tắt loa/lỗi TTS (`VT-14`).

### UP-14 · Cổng Review 2 — Kiểm soát Hồi quy, Đồng bộ SSOT & Mở khóa M5 — A và B `[Tier S · Bắt buộc]`
- [x] Chạy đầy đủ trên **bản ứng viên local**: `ruff`, `mypy`, `pytest` PG16 (toàn bộ 47 ca cũ + ca Review 1 + ca Upgrade), `tests/architecture/` (0 vi phạm ranh giới import, 0 giữ DB lock khi gọi LLM), `eslint`, `tsc`, `next build`, `pnpm audit`, và toàn bộ Playwright E2E (16 ca `STANDARD_10M` + ca `STEWARD_3M2`).
- [x] Đồng bộ các tài liệu chuẩn chịu tác động từ các field optional mới (`02. BRD.md`, `07. API contracts.md`, `08. Frontend development guide.md`, `11. Testing & Evaluation Strategy.md`, `12. AI Agent Design.md`, `13. Voice Interaction Design.md`) và export/cập nhật `TrustPay-Contracts/public-openapi.yaml` + schemas.
- [ ] Rollout digest mới lên `https://trustpay.duckdns.org` (`TRUSTPAY_PROVIDER_MODE=live`), chạy `smoke-https.sh --verify-m4` và kiểm mic/loa thật trên Chrome desktop + mobile (`M4-07`). *(Chờ operator commit/push và chạy deploy EC2 sau bước Review 2 local.)*
- [x] Lập biên bản **Review 2** trong `TrustPay-Docs/work/review2/README.md` (trạng thái, kết quả test thực đo, thay đổi & giới hạn còn lại, điều kiện mở M5).

---

## 5. Ràng buộc Hợp đồng & Lưu ý tương thích ngược khi triển khai

Để không phá vỡ các bài test M1–M4 và vẫn mở rộng mượt mà trong 2 ngày:
1. **Chỉ bổ sung field response tùy chọn (Additive-only trong `/api/v1`):** Các trường mới (`spendingPlan`, `planImpact`, `riskSignals`, `billComparison`) đều là trường optional/nullable trên DTO hiện hữu hoặc nằm trong endpoint đọc bổ sung cùng profile `R` (có cookie + ownership theo phiên), không phá vỡ các client/test cũ.
2. **Không mở rộng quyền DB cho bảng bất biến:** Kế hoạch chi tiêu lưu trong `conversations.state_data` (đã có quyền `UPDATE` theo phiên từ M1); không thêm quyền sửa/xóa cho `trustpay_runtime` trên `ledger_entries`, `receipts`, `transactions`, `mandates`, `draft_versions`, `security_events`.
3. **Không tăng số lượt LLM ngoài ngân sách:** Tính toán VND cho kế hoạch (`UP-03`), tính độ lẹm khoản chừa (`UP-06`), tính chênh lệch hóa đơn (`UP-12`) và phát hiện tín hiệu Anti-Fraud (`UP-08`) đều chạy **tất định bằng Python/SQL (0ms LLM overhead)** — đảm bảo độ trễ text vẫn giữ vững dưới ngưỡng `Q-05` (`median ≤ 8s`, thực đo hiện `~1,4s`).
4. **Quy tắc cắt giảm an toàn nếu ngày 27/11 bị trễ:** Bảo toàn tuyệt đối **Tier S** (`UP-01`, `UP-03`, `UP-04`, `UP-06`, `UP-07`, `UP-08`, `UP-09`, `UP-14`); chỉ dời hoặc giản lược một phần **Tier A** (`UP-13` → `UP-12` → `UP-02` hold-to-talk) nếu cần giữ đúng mốc **Review 2 sáng 28/11** và **M5 chiều 28/11**.

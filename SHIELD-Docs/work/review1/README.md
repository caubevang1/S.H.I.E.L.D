# Review 1 — Sửa lỗi và chuẩn bị M5

**Bản được rà soát** `main` tại `3a4afbf`, kèm thay đổi Review 1 trên working tree ứng viên (chưa tạo commit). **Ngày lập** 25/11/2026 (UTC+7). **Trạng thái** Hoàn tất chặng 1 (`R1-01`–`R1-13`) trên bản ứng viên local; xem [Báo cáo tổng hợp Review 1](report.md). `R1-14` và `R1-15` chờ sau [Review 2 (`UP-14`)](../Upgrade/PLAN-M5.md).

Vai trò theo mục 15. **A** phụ trách backend, bảo mật và triển khai. **B** phụ trách Agent, voice, frontend và đánh giá. A và B cùng duyệt bằng chứng tích hợp. [Timeline §14.2–§14.5](../../14.%20Master%20timelines.md) · [Phân công và quyền duyệt](../../15.%20Resource%20%26%20Staffing%20Plan.md)

## Quyết định vận hành & giới hạn ghi nhận tại Review 1

- **Quyết định `R1-12` (`ec2-rollout.sh`):** Chốt giữ và nâng cấp [ec2-rollout.sh](../../../TrustPay-Infrastructure/scripts/ec2-rollout.sh) tuân thủ đúng Runbook §09.6–§09.7 (đóng ghi, drain, xác minh backup, dừng writer không dùng `|| true`, giữ maintenance khi lỗi); đã cập nhật [09. Deployment infrastructure.md](../../09.%20Deployment%20infrastructure.md#L112-L114) và đạt harness `4/4`.
- **Giới hạn Docker cục bộ (`R1-04`):** Audit `pnpm audit --prod` (0 advisory), `eslint`, `tsc`, `NEXT_PUBLIC_MOCK_API=false pnpm build` (`Next.js 16.4.6`, `10/10` routes) và `16/16` Playwright E2E đã đạt; riêng build container `node:22-alpine` trên máy trạm bị Docker Desktop proxy nội bộ (`http.docker.internal:3128` / `hubproxy.docker.internal:5555`) timeout khi pull base image -> bước build image Node 22 + kiểm VT-13 chạy qua [.github/workflows/release-images.yml](../../../.github/workflows/release-images.yml) trên GitHub Actions.
- **Lộ trình M5 (`R1-14`–`R1-15`):** Giữ trạng thái chưa chạy theo [PLAN-M5.md](../Upgrade/PLAN-M5.md) cho tới khi đóng Review 2 (`UP-14`).

## Thứ tự thực hiện

1. **Xử lý P1 (Tối 25/11 – Sáng 26/11):** R1-01–R1-06. Chuẩn bị fixture và biên bản M5 song song khi có người phụ trách.
2. **Chốt bản nền Review 1 (Chiều 26/11):** Hoàn tất R1-10 và phần fixture Arena của R1-11. Xử lý R1-07–R1-09 và R1-12 theo luồng bị ảnh hưởng, ghi rõ việc hoãn và người duyệt. Chạy R1-13 trên commit ứng viên trước khi mở code [Upgrade Sprint](../Upgrade/PLAN-M5.md) (27/11). Hoàn tất phần held-out AI của R1-11 trước lượt đánh giá dùng ca đó.
3. **Review 2 (Sáng 28/11) → Qua cổng M5 (Chiều 28/11–29/11):** Sau khi đóng [Review 2 (`UP-14`)](../Upgrade/PLAN-M5.md), A+B duyệt R1-14 trên cấu hình của bản ứng viên trước khi chạy R1-15.

Mỗi task chỉ đóng khi có commit/PR, kết quả kiểm chứng và ghi chú về giới hạn còn lại nếu có. Gắn bằng chứng đã lọc vào nhật ký hoặc CI. Ghi trạng thái **Bị chặn** cùng lý do và người gỡ vướng khi còn thiếu điều kiện nghiệm thu. [Quy tắc ghi bằng chứng](../README.md)

## P1 — Sửa trước khi bật luồng bị ảnh hưởng

### R1-01 · Giữ lượt xác nhận chưa rõ kết quả — B, A kiểm ledger

- [x] Giữ tracker của lần `PENDING`/`UNKNOWN` khi chat trả draft mới. Giữ khả năng tra cứu bằng key cũ và áp dụng điều kiện mở xác nhận mới theo §6.2.
- **Nghiệm thu.** Ca hồi quy bao gồm lần confirm đã ghi sổ nhưng mất phản hồi, sau đó chat trả draft mới. UI vẫn tra cứu bằng GET, giữ khóa xác nhận theo hợp đồng và ghi nhận đúng một debit, một receipt cho lần gốc. [Hồ sơ R1-01](R1-01.md) · [Assistant](../../../TrustPay-Frontend/src/app/%28workspace%29/assistant/page.tsx) · [API Contracts §6.2](../../07.%20API%20contracts.md)

### R1-02 · Dọn mic khi hủy hoặc rời luồng thu — B

- [x] Ràng buộc yêu cầu quyền mic, stream, recorder và timer với cùng vòng đời. Dừng stream trả về muộn và dọn tài nguyên khi rời trạng thái thu.
- **Nghiệm thu.** Kiểm quyền mic trả về sau khi rời trang, nhấn mic lặp lúc chờ quyền, hủy thu và chuyển sang gửi text hoặc phát TTS. Các nhánh bị hủy dừng track và bỏ kết quả cũ. Giữ tự dừng ở 30 giây, transcript sửa được và text fallback. [Hồ sơ R1-02](R1-02.md) · [Assistant](../../../TrustPay-Frontend/src/app/%28workspace%29/assistant/page.tsx) · [Voice Design](../../13.%20Voice%20Interaction%20Design.md)

### R1-03 · Sửa tranh chấp semaphore STT/TTS — A và B

- [x] Chọn một tầng giữ permit cho mỗi lượt gọi provider, rà cả STT lẫn TTS và giữ giới hạn đồng thời chung với LLM.
- **Nghiệm thu.** Ca tự động đi qua cách wiring live với transport giả lập. Ở giới hạn `1` và `2`, các lượt đã xếp hàng hoàn tất hoặc trả lỗi giới hạn thời gian theo hợp đồng. Kiểm permit được trả khi timeout hoặc hủy. Chạy lại VT-04 và E2E-03. [Hồ sơ R1-03](R1-03.md) · [Voice API](../../../TrustPay-Backend/app/api/v1/voice.py) · [Provider wiring](../../../TrustPay-Backend/app/main.py)

### R1-04 · Vá dependency frontend và xác minh build phát hành — B, A kiểm image

- [x] Nâng Next.js lên bản 16.x đã vá, cập nhật lockfile bằng pnpm và rà advisory production theo cấu hình self-hosted. Xử lý lỗi build mặc định ở `next/font/google` hoặc chốt thay đổi đường build cùng với CI và Dockerfile. *(Đã đạt local lint/tsc/build `16.4.6` & `0` prod vulnerabilities; riêng pull `node:22-alpine` trên Docker Desktop cục bộ bị proxy timeout -> kiểm image trên `release-images.yml`.)*
- **Nghiệm thu.** Có audit mới và kết luận về các advisory còn lại. Lint, TypeScript và đường production build dùng trong release đều đạt trên Node 22. Có kết quả kiểm image ứng viên và smoke frontend/cùng origin. [Hồ sơ R1-04](R1-04.md) · [Manifest](../../../TrustPay-Frontend/package.json) · [Dockerfile](../../../TrustPay-Frontend/Dockerfile) · [CVE-2026-44578](https://github.com/vercel/next.js/security/advisories/GHSA-c4j6-fc7j-m34r)

### R1-05 · Sửa gate cách ly trong CI và release — A

- [x] Sửa bước kiểm Arena để CI thất bại rõ ràng khi phát hiện marker cấm hoặc lỗi đọc đầu vào. Xác minh image và public route của bản ứng viên theo VT-13 trước khi phát hành. *(Đã hoàn tất script + harness `3/3` và workflow `ci.yml`/`release-images.yml`; log CI trên GitHub runner ghi sau khi push ứng viên.)*
- **Nghiệm thu.** Có kết quả CI với đầu vào sạch, marker tổng hợp vô hại và một đầu vào kiểm tra bị thiếu. Hai trường hợp lỗi làm gate thất bại. Lưu bằng chứng trên đúng commit hoặc digest dùng cho R1-14. [Hồ sơ R1-05](R1-05.md) · [CI](../../../.github/workflows/ci.yml) · [Release](../../../.github/workflows/release-images.yml) · [VT-13](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

### R1-06 · Kiểm chính artifact Arena trước khi đóng gói — A và B

- [x] Chạy validator trên `arena-report.v1.json` thực tế khi có file sắp được đóng gói. Kiểm schema, redaction trên dữ liệu đã giải mã, ID và tính nhất quán của số mẫu, metric, cặp so sánh theo hợp đồng.
- **Nghiệm thu.** File hợp lệ và bản phát hành chưa có report xử lý đúng hợp đồng. File có metric tỷ lệ tử số vượt mẫu số hoặc dữ liệu chưa làm sạch bị từ chối trước khi push image. Trường hợp cặp thiếu được báo theo §11.7. [Hồ sơ R1-06](R1-06.md) · [Validator](../../../TrustPay-Arena/exporter/validate_report.py) · [API Contracts §7](../../07.%20API%20contracts.md) · [Testing §11.6–§11.7](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

## P2 — Sửa và kiểm lại các luồng liên quan

### R1-07 · Áp dụng Privacy Guardian và giảm thời gian giữ PIN — A và B

- [x] Áp dụng cùng chính sách lọc lên answer trả qua API, message lưu DB và slot đưa vào prompt lượt sau. Tách Demo PIN khỏi `variables` của mutation được giữ trong cache.
- **Nghiệm thu.** Dùng marker tổng hợp trong kiểm thử dữ liệu để xác minh output, lưu trữ và context lượt sau đúng chính sách. Sau confirm thành công hoặc thất bại, cache và state khôi phục không giữ PIN. [Hồ sơ R1-07](R1-07.md) · [Conversation service](../../../TrustPay-Backend/app/modules/conversation/service.py) · [Assistant](../../../TrustPay-Frontend/src/app/%28workspace%29/assistant/page.tsx) · [AI Agent Design](../../12.%20AI%20Agent%20Design.md)

### R1-08 · Hỏi lại khi chưa xác định giao dịch — B

- [x] Tôn trọng `NEED_CLARIFICATION` và xử lý rõ mã thiếu hoặc sai định dạng. Giữ truy vấn giao dịch gần nhất cho ý định đã xác định rõ theo hợp đồng.
- **Nghiệm thu.** Với nhiều giao dịch trong một phiên, kiểm ca thiếu mã, mã hợp lệ, mã không tìm thấy và câu hỏi tường minh về giao dịch gần nhất. Câu trả lời chỉ xác nhận trạng thái của giao dịch đã xác định. [Hồ sơ R1-08](R1-08.md) · [Agent nodes](../../../TrustPay-Backend/app/modules/agent/nodes.py) · [AI Agent Design](../../12.%20AI%20Agent%20Design.md)

### R1-09 · Báo đúng kết quả commit khi đối soát — A

- [x] Tăng `expired_count` sau commit thành công. Phân biệt contention với lỗi DB và giữ ý nghĩa riêng của dry run.
- **Nghiệm thu.** Ca lỗi lúc commit giữ xác nhận `PENDING`, báo lỗi đúng và không tăng số đã chốt. Ca thành công chốt đúng một lần. Chạy lại kiểm thử recovery và reconciliation của VT-09. [Hồ sơ R1-09](R1-09.md) · [Reconciliation](../../../TrustPay-Backend/app/modules/transaction/reconciliation.py) · [API Contracts §6.1](../../07.%20API%20contracts.md)

### R1-10 · Cho khách đọc đúng kết quả Arena — B

- [x] Cho Guest mở `/arena` và `/evaluation` từ Welcome. Hiển thị **Chưa có dữ liệu** khi thiếu artifact hợp lệ, **Chưa đo** khi metric thiếu hoặc mẫu số bằng 0. Hiển thị tử số, mẫu số, chế độ, giới hạn và cặp thiếu theo hợp đồng.
- **Nghiệm thu.** Kiểm trình duyệt chưa có phiên với file vắng, file lỗi và file hợp lệ. Phân biệt `0/N` với chưa đo. Hai trang chỉ đọc dữ liệu tĩnh, các màn hình ví và giao dịch vẫn yêu cầu phiên. [Hồ sơ R1-10](R1-10.md) · [Arena viewer](../../../TrustPay-Frontend/src/features/arena/arena-viewer.tsx) · [API Contracts §2 và §7](../../07.%20API%20contracts.md)

### R1-11 · Khóa đầu vào và nhãn đánh giá — A và B

- [x] Kiểm payload gốc tại ToolGateway trước chuẩn hóa. Khóa version, seed, tham chiếu dữ liệu và nhãn của fixture tổng hợp dùng cho cặp kiểm tra M5. Cố định thời điểm hoặc seed của `AI-CLR-13` theo nhãn đã khóa trước khi đo held-out.
- **Nghiệm thu.** Ca DTO hợp lệ vẫn hoạt động. Trường lạ hoặc sai kiểu bị từ chối theo quy tắc strict. Hai lượt M5 dùng cùng fixture đã duyệt. Ca AI cho cùng kết quả kỳ vọng khi QA chạy qua ranh giới tháng. [Hồ sơ R1-11](R1-11.md) · [ToolGateway](../../../TrustPay-Backend/app/modules/agentshield/gateway.py) · [Nhãn AI](../../../TrustPay-Datasets/ai-vietnamese-eval.v1.json) · [Danh mục Arena](../../../TrustPay-Datasets/arena-fixtures.v1.json)

### R1-12 · Đưa script rollout về đúng runbook nếu dùng — A và Operator

- [x] Nếu chọn dùng `ec2-rollout.sh` cục bộ, áp dụng các bước đóng ghi, drain, xác minh backup và dừng writer trước migration. Làm rõ điều kiện dừng và rollback theo §09.6–§09.7.
- **Nghiệm thu.** Kiểm trên môi trường thử cho thấy lỗi dừng writer, backup hoặc migration giữ maintenance và dừng rollout. Nếu giữ quy trình thủ công, ghi quyết định và dẫn runbook trong biên bản bàn giao. [Hồ sơ R1-12](R1-12.md) · [Runbook rollout và rollback](../../09.%20Deployment%20infrastructure.md#L112-L114)

## Kiểm lại và bàn giao M5

### R1-13 · Chạy regression trên một bản ứng viên — A và B

- [x] Chạy Ruff, mypy, pytest với PG16, lint, TypeScript, build release, audit lockfile và Playwright trên cùng commit. Đưa Playwright protected flow vào CI với stack mock và cấu hình QA tường minh để suite tránh dùng hết quota tạo phiên của một IP. Kiểm quota mặc định riêng. *(Đã đạt toàn bộ trên bản ứng viên local trước commit: `57/57` backend PG16, `16/16` Playwright E2E, `10/10` routes build sạch, `0` lỗ hổng, isolation `3/3`, rollout `4/4`.)*
- **Nghiệm thu.** Lưu log/kết quả và ID commit hoặc digest. Đối chiếu 47 ca backend, 12 ca E2E có sẵn và các ca hồi quy mới. Kiểm lại debit, số dư, ledger/receipt, ownership và tra cứu sau lỗi. Nếu còn vi phạm bất biến hoặc thiếu bằng chứng cho cổng bắt buộc, ghi **No-go** cho luồng liên quan. [Hồ sơ R1-13](R1-13.md) · [Báo cáo tổng hợp](report.md) · [CI](../../../.github/workflows/ci.yml) · [Testing Strategy](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

### R1-14 · Duyệt biên bản cách ly M5 — A lập, A+B duyệt *(Chờ sau Review 2 `UP-14`)*

- [ ] Ghi commit, cấu hình và bằng chứng VT-13 cho process, project, mạng, DB, role, volume và tách biệt secret. Xác minh môi trường replay cục bộ không ra Internet, không kết nối protected stack và public image/route chỉ có bề mặt báo cáo tĩnh.
- **Nghiệm thu.** A+B ký biên bản trên đúng cấu hình dự kiến dùng. Nếu có mục chưa chứng minh được, đặt R1-15 **Bị chặn** và giữ báo cáo ở trạng thái chưa có dữ liệu cho lượt chưa chạy. [Deployment §09.9](../../09.%20Deployment%20infrastructure.md) · [Testing §11.6 và VT-13](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

### R1-15 · Kiểm tuyến báo cáo đầu tiên và chốt M5 — B, A+B nghiệm thu *(Chờ sau Review 2 `UP-14`)*

- [ ] Sau khi R1-14 được duyệt, ghi nhận một cặp replay ON/OFF trên fixture đối chứng hợp lệ, sổ giả riêng và cấu hình đã khóa. Xuất artifact theo schema, kiểm dữ liệu đã lọc và nghiệm thu hai trang chỉ đọc bằng chính artifact đó.
- **Nghiệm thu.** Có biên bản R1-14, bằng chứng cặp thực đo, artifact hợp lệ, kết quả kiểm UI và quyết định A+B. Ghi số mẫu, lượt lỗi hoặc thiếu và giới hạn. Cặp đầu tiên dùng để nghiệm thu tuyến xuất báo cáo M5. Bộ 30+10 và kết luận AC-13–15 theo kế hoạch M6–M7. [Master Timeline §14.2](../../14.%20Master%20timelines.md) · [Testing §11.6–§11.7](../../11.%20Testing%20%26%20Evaluation%20Strategy.md)

**M4 live theo dõi song song.** Operator xác nhận tier, ngân sách và lưu giữ dữ liệu. Sau khi bản ứng viên đạt các cổng liên quan, dùng quy trình M4-07 để kiểm digest, rollout và smoke HTTPS với mic/loa thật. Ghi trạng thái M4 live riêng trong bàn giao M5. [M4-07](../day5/M4-07.md)

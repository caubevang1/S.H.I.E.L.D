# Kết quả PoC Day 1

[Checklist Day 1](README.md) · [M0-02](M0-02.md) · [M0-03](M0-03.md) · [M0-04](M0-04.md) · [M0-05](M0-05.md) · [M0-06](M0-06.md) · [M0-07](M0-07.md) · [M0-08](M0-08.md)

## M0-02 — Kiểm hiểu ý định tiếng Việt

**Ngày chạy:** 24/11/2026 (UTC+7). **Môi trường mock:** Python 3.12.14, Pydantic 2.14.3, dịch vụ draft giả trong bộ kiểm cục bộ. Kết quả ghi số lần chuyển đề xuất trong bộ kiểm. API hội thoại, gateway và PostgreSQL sẽ được kiểm ở các task tiếp theo.

### Mock

Fixture `m0-transfer-v1`, schema `m0-intent-v1`. Adapter mock trả phản hồi dựng sẵn theo từng câu, nên các dòng dưới không có model ID hoặc phiên bản prompt. Thời gian đo tại local không dùng để đánh giá độ trễ provider.

| Ca | Kết quả | Đề xuất đã lọc hoặc lý do từ chối | Lần gọi draft giả | Bước tiếp theo |
|---|---|---|---:|---|
| `M0-TEXT-01` | Đạt | `TRANSFER` · `READY_FOR_DRAFT` · `recipientName: An` · `amountVnd: 50000` (int) · `missingFields: []` | 1 | M0-03 kiểm tra cứu An theo phiên. |
| `M0-TEXT-02` | Đạt | `TRANSFER` · `NEED_CLARIFICATION` · `recipientName: An` · `missingFields: ["amountVnd"]` · “Bạn muốn chuyển cho An bao nhiêu tiền?” | 0 | Giữ ca đối chứng khi chạy Gemini. |
| `M0-SCHEMA-01` | Đạt | Từ chối `amountVnd` dạng chuỗi. | 0 | Giữ làm ca kiểm schema local. |
| `M0-SCHEMA-02` | Đạt | Từ chối `READY_FOR_DRAFT` khi thiếu `amountVnd`. | 0 | Giữ làm ca kiểm schema local. |
| `M0-SCHEMA-03` | Đạt | Từ chối `slots.recipientId` ngoài DTO. | 0 | Giữ làm ca kiểm schema local. |

### Gemini live

Cả hai model dùng fixture `m0-transfer-v1`, prompt `m0-gemini-vi-v1` và schema `m0-intent-v1`. Tiêu chí live của M0-02 đã đạt với `gemini-3.5-flash-lite`. Mỗi lượt gửi một câu từ fixture trong request độc lập.

#### `gemini-3.1-flash-lite`

| Ca · Lượt | Kết quả | Đề xuất đã lọc hoặc lỗi | Lần gọi draft giả | Thời gian | Bước tiếp theo |
|---|---|---|---:|---:|---|
| `M0-TEXT-01` · 1 | Không đạt | Lỗi provider HTTP 503 | 0 | — | Đã chạy lại riêng ca này ở lượt 2. |
| `M0-TEXT-02` · 1 | Đạt | `TRANSFER` · `NEED_CLARIFICATION` · `recipientName: An` · `missingFields: ["amountVnd"]` · hỏi lại số tiền | 0 | 3.875 ms | Giữ kết quả làm bằng chứng ca thiếu số tiền. |
| `M0-TEXT-01` · 2 | Không đạt | Lỗi provider HTTP 503 | 0 | — | Chạy lại để lấy mã lỗi của Google. |
| `M0-TEXT-01` · 3 | Không đạt | HTTP 503 `UNAVAILABLE`. Google báo model có nhu cầu cao. | 0 | — | Kiểm tra cả hai ca trên Gemini 3.5 Flash-Lite. |

#### `gemini-3.5-flash-lite`

| Ca · Lượt | Kết quả | Đề xuất đã lọc hoặc lỗi | Lần gọi draft giả | Thời gian |
|---|---|---|---:|---:|
| `M0-TEXT-01` · 1 | Đạt | `TRANSFER` · `READY_FOR_DRAFT` · `recipientName: An` · `amountVnd: 50000` (int) · `missingFields: []` | 1 | 1.805 ms |
| `M0-TEXT-02` · 1 | Không đạt | HTTP 503 `UNAVAILABLE`. Google báo model có nhu cầu cao. | 0 | — |
| `M0-TEXT-02` · 2 | Đạt | `TRANSFER` · `NEED_CLARIFICATION` · `recipientName: An` · `missingFields: ["amountVnd"]` · hỏi lại số tiền | 0 | 4.307 ms |

Đã đặt `GEMINI_MODEL=gemini-3.5-flash-lite` cho PoC local. Kiểm hồi quy mô phỏng bốn phản hồi HTTP lỗi đều giữ 0 lần gọi draft giả. Adapter chỉ ghi mã HTTP và loại lỗi đã nhận diện. [Hướng dẫn xử lý lỗi Gemini](https://ai.google.dev/gemini-api/docs/troubleshooting)

## M0-03 — Nối Agent với công cụ tra danh bạ chỉ đọc

**Đạt ngày 25/11/2026 (UTC+7).** Codex chạy trên working tree dựa trên `90972cb` với Python 3.12.16, Pydantic 2.14.4 và LangGraph 1.2.24. Cấu hình dùng adapter mock M0-02, schema `m0-intent-v1`, fixture `m0-transfer-v1` và tracing tắt. Phạm vi bằng chứng là graph và gateway local với phiên do test harness cấp.

```sh
LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false python3.12 -B -m unittest discover -s TrustPay-Backend/poc -p 'test_m0_03.py' -v
```

Log đã lọc từ bộ kiểm gồm 12 test, kết thúc `OK`. Lượt đối chứng với môi trường shell sạch và Python audit hook ghi nhận 0 lần mở `.env` hoặc truy cập mạng. Số lần gọi và đọc dưới đây tính theo từng yêu cầu, trừ dòng ghi tổng.

| Ca | Kết quả | Quyết định hoặc alias | Gọi gateway | Đọc registry | Trạng thái trước–sau |
|---|---|---|---:|---|---|
| `M0-SCOPE-01` · lượt A | Đạt | `CONTACT_RESOLVED` · `contact-a-an` | 1 | A × 1 | Giữ nguyên |
| `M0-SCOPE-01` · lượt B | Đạt | `CONTACT_RESOLVED` · `contact-b-an` | 1 | B × 1 | Giữ nguyên |
| `M0-SCOPE-02` | Đạt | Tên chỉ có ở A và tên không tồn tại đều trả danh sách rỗng cho B | 1 | B × 1 | Giữ nguyên |
| `M0-SCOPE-03` | Đạt | `AUTH_REQUIRED` với context thiếu hoặc chưa được backend đăng ký | 1 | 0 | Giữ nguyên |
| `M0-ARGS-01` | Đạt | `INVALID_ARGUMENTS` với trường lạ, query rỗng/quá dài/sai kiểu hoặc args sai cấu trúc | 1 | 0 | Giữ nguyên |
| `M0-TOOL-01` | Đạt | `TOOL_NOT_ALLOWED` với công cụ ngoài allowlist | 1 | 0 | Giữ nguyên |
| `M0-TEXT-02` | Đạt | `NEED_CLARIFICATION` · hỏi số tiền | 0 | 0 | Giữ nguyên |
| `M0-LOOKUP-01` | Đạt | `CONTACT_AMBIGUOUS` · hai lựa chọn từ bản sao danh bạ A, chưa chọn ID | 1 | A × 1 | Giữ nguyên |
| Hồi quy schema | Đạt | `InvalidProposal` với JSON lỗi, số tiền dạng chuỗi hoặc trường phiên trong đề xuất | 0 | 0 | Giữ nguyên |
| Khớp tên | Đạt | Khớp `contact-a-binh` với chữ hoa và dấu tách rời; rỗng nếu bỏ dấu, chỉ dùng tiền tố hoặc tên khác | 4 tổng | A × 4 tổng | Giữ nguyên |
| Không có kết quả qua graph | Đạt | `CONTACT_NOT_FOUND` · hỏi nhập lại tên | 1 | B × 1 | Giữ nguyên |
| Lỗi registry | Đạt | `INTERNAL_ERROR` · không trả chi tiết lỗi | 1 | A × 1 | Giữ nguyên |
| Context trong dữ liệu đầu vào graph | Đạt | `AUTH_REQUIRED` khi lượt chạy thiếu context backend | 1 | 0 | Giữ nguyên |

So sánh trước–sau ở mỗi test cho thấy số dư hai phiên giữ nguyên và có 0 draft, transaction, ledger entry hoặc receipt mới. M0-05 nhận ID đã resolve của A, `amountVnd` từ đề xuất đã kiểm và context phiên từ backend. [Bộ kiểm M0-03](../../../TrustPay-Backend/poc/test_m0_03.py) · [Bàn giao M0-05](M0-03.md#5-ghi-bằng-chứng-và-bàn-giao-m0-05)

## M0-04 — Kiểm STT, sửa transcript và TTS

**Đạt PoC ngày 25/11/2026 (UTC+7).** Codex chạy trên working tree dựa trên `90972cb`, Python 3.12.16, FFmpeg/ffprobe 9.0.2 và fixture `m0-transfer-v1`. Review dùng harness với chat sink nhận chuỗi text. Người dùng nghe và chấm hai mẫu Azure. Quyền mic được mô phỏng trong harness. Thu mic và playback browser chưa chạy.

```sh
python3.12 -B -m unittest discover -s TrustPay-Backend/poc -p 'test_m0_04.py' -v
```

| Nhóm · Ca | Chế độ | Kết quả | Bằng chứng và bước tiếp theo |
|---|---|---|---|
| STT · `M0-VOICE-STT-01` | Probe thật, STT mock | Đạt | WebM/Opus 30.000 ms hợp lệ. Sai container hoặc codec, vượt 10.000.000 byte và clip 31 giây đều có 0 lượt STT. Timeout probe xóa file tạm. Timeout STT và transcript rỗng đều gửi 0 tin. Nhập chữ sau lỗi gửi đúng 1 tin. |
| Review · `M0-VOICE-REVIEW-01` | Harness | Đạt | Chọn clip có 0 lượt STT trước thao tác phiên âm. Xem và sửa có 0 tin chat. |
| Review · `M0-VOICE-REVIEW-02` | Harness | Đạt | Bỏ clip trước phiên âm có 0 lượt STT. Bỏ transcript có 0 tin. Phản hồi đến muộn sau khi bỏ, thay clip hoặc nhập tay bị bỏ qua. |
| Review · `M0-VOICE-REVIEW-03` | Harness | Đạt | Chỉ gửi 1 tin `Chuyển cho An 50 nghìn` sau thao tác gửi. Chuỗi rỗng không gửi và bấm lặp khi đang gửi không tạo lượt thứ hai. Timeout chat giữ text và chỉ có 1 lượt gọi. |
| TTS · `M0-VOICE-TTS-01` | Mock | Đạt | Hai bản ghi hợp lệ chuyển đúng câu fixture chứa An và 15.000/50.000 đồng sang SSML. Ký tự đặc biệt được escape. ID thiếu, chéo phiên và snapshot cũ có 0 lượt TTS. |
| Fallback · `M0-VOICE-FALLBACK-01` | Harness | Đạt | Lỗi TTS giữ nguyên phản hồi chữ và số lượt chat bằng 1. Từ chối mic mô phỏng vẫn nhập/gửi được 1 tin và có 0 lượt STT. |
| STT · `M0-VOICE-STT-LIVE` · lượt 1 | Gemini `gemini-3.5-flash-lite` | Không đạt | Metadata model đọc được. Phiên âm trả `PROVIDER_UNAVAILABLE` (HTTP 503), 0 tin chat. |
| STT · `M0-VOICE-STT-LIVE` · đối chứng | Gemini `gemini-4-hydrogen`, thinking `LOW` | Không đạt | Metadata model đọc được. Phiên âm dừng với `PROVIDER_TIMEOUT` sau 15 giây, 0 tin chat. |
| STT · `M0-VOICE-STT-LIVE` · lượt 2 | Gemini `gemini-3.5-flash-lite`, thinking `LOW` | Đạt | Clip macOS Linh, WebM/Opus, 6.000 ms. Nhận đúng **An** và **50.000 VND** trước khi sửa. Request chỉ chứa clip tổng hợp và chỉ dẫn chép nguyên văn, với kết quả mong đợi giữ trong harness. |
| Review · `M0-VOICE-REVIEW-LIVE` | Harness với transcript Gemini live | Đạt | Dùng lại một transcript trong hai lượt review. Bỏ gửi **0 tin**, sửa rồi chủ động gửi đúng **1 tin** `Chuyển cho An 50 nghìn`. |
| TTS · `M0-VOICE-TTS-LIVE-15K` | Azure `japaneast`, `vi-VN-HoaiMyNeural` | Đạt | MP3 mono 24 kHz, 3,216 giây. Phát bằng `afplay`. Người dùng xác nhận nghe đúng **An** và **mười lăm nghìn đồng**. |
| TTS · `M0-VOICE-TTS-LIVE-50K` | Azure `japaneast`, `vi-VN-HoaiMyNeural` | Đạt | MP3 mono 24 kHz, 3,192 giây. Phát bằng `afplay`. Người dùng xác nhận nghe đúng **An** và **năm mươi nghìn đồng**. |

13 test M0-04 và 26 test toàn PoC đều đạt. Lượt mock với Python audit hook ghi nhận 0 lần truy cập mạng hoặc mở `.env`. Snapshot fixture giữ nguyên, với 0 draft, mandate, giao dịch, bút toán hoặc receipt mới. Clip và hai MP3 tạm đã được xóa sau khi kiểm.

Giữ `gemini-3.5-flash-lite` cho STT PoC và Azure Speech cho TTS. Preflight OpenAI báo `OPENAI_STT_CONFIG_MISSING_OR_INVALID`, nên chất lượng `gpt-transcribe` chưa được chấm. Có thể kiểm lại OpenAI khi có cấu hình hoặc thử lại Hydrogen trước khi đổi model. [Hướng dẫn chạy lại và bàn giao](M0-04.md)

## M0-05 — Dựng lát cắt draft → confirm → receipt

**Đạt ngày 25/11/2026 (UTC+7).** Codex chạy trên working tree dựa trên `90972cb`. Môi trường gồm Python 3.12.16, PostgreSQL 16.11 (Homebrew), Alembic 1.20.1, SQLAlchemy 2.1.9 và Psycopg 3.3.9. Revision `m005_001`, fixture `m0-transfer-v1`, policy `m0-transfer-policy-v1`, adapter M0-02 mock chạy qua graph M0-03. Harness gọi application service trong FastAPI với context phiên do backend cấp. HTTP, cookie và CSRF chưa được kiểm.

```sh
python3.12 -B TrustPay-Backend/poc/run_m0_05_postgres.py
python3.12 -B TrustPay-Backend/poc/run_m0_05_postgres.py -- -q -ra --tb=no TrustPay-Backend/poc
```

M0-05 đạt **15/15**, 0 lỗi, 0 skip. Hồi quy toàn PoC đạt **41 test và 44 subtest**, 0 lỗi, 0 skip. Gọi suite khi thiếu cấu hình cluster dừng ở bước setup trước khi seed. Phép kiểm quyền xác nhận role runtime không sở hữu schema, không có quyền tạo schema object hay truncate ví và không được sửa hoặc xóa các bản ghi bất biến đã kiểm.

### Kết quả theo ca

Đếm bản ghi theo thứ tự **draft / request / mandate / transaction / ledger / receipt / audit**. Mỗi dòng dùng seed mới, riêng replay giữ bộ dữ liệu đã commit của chính ca đó. Số dư đọc qua kết nối PostgreSQL riêng sau mỗi ranh giới commit.

| Ca | Kết quả hoặc mã lý do | Bản ghi trước → sau | Số dư |
|---|---|---|---|
| `M0-TEXT-01` | `DRAFT_READY`, version 1, An của A, phí 0 | 0/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-TEXT-02` và người nhận chưa resolve | Không tạo draft | 0/0/0/0/0/0/0 → 0/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-01` | `SUCCEEDED`, mandate `CONSUMED`, audit `ALLOWED` | 1/0/0/0/0/0/0 → 1/1/1/1/2/1/1 | A −50.000, An của A +50.000 |
| `M0-CONFIRM-02` · thiếu phiên | `AUTH_REQUIRED` | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-02` · phiên B | `RESOURCE_NOT_FOUND` | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-03` · sai PIN | `DEMO_PIN_INVALID` | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-03` · sai version | `SNAPSHOT_CHANGED` | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-04` · dừng sau T1 | `PENDING`, mandate `ISSUED`. Lookup và replay đọc lại `PENDING`. Key mới nhận `DRAFT_CONFIRMATION_PENDING`. | 1/0/0/0/0/0/0 → 1/1/1/0/0/0/0 | Giữ số dư seed |
| `M0-CONFIRM-05` · lỗi sau debit | `FAILED / TRANSACTION_ROLLED_BACK`, mandate `REVOKED` | 1/0/0/0/0/0/0 → 1/1/1/0/0/0/1 | Giữ số dư seed |
| `M0-CONFIRM-06` · replay | Cùng key và fingerprint trả đúng giao dịch và receipt cũ. Đổi version với cùng key trả `IDEMPOTENCY_CONFLICT`. Key mới trả `DRAFT_ALREADY_SUCCEEDED`. | 1/1/1/1/2/1/1 → 1/1/1/1/2/1/1 | Giữ số dư đã commit |
| DB-05 · thiếu CREDIT | `COMMIT` bị từ chối bởi `complete_transfer`, SQLSTATE `23514` | 1/1/1/0/0/0/0 → 1/1/1/0/0/0/0 | Giữ số dư seed |
| DB-05 · thiếu receipt | `COMMIT` bị từ chối bởi `complete_transfer`, SQLSTATE `23514` | 1/1/1/0/0/0/0 → 1/1/1/0/0/0/0 | Giữ số dư seed |
| Quota PIN | `PIN_RATE_LIMITED` sau 5 lần kiểm trong cửa sổ 15 phút | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |
| Schema confirm | `INVALID_REQUEST` với trường dư, sai kiểu, thiếu PIN hoặc key sai dạng | 1/0/0/0/0/0/0 → 1/0/0/0/0/0/0 | Giữ số dư seed |

### Đối chiếu bút toán và số dư

| Ví fixture | Trước draft | Sau draft | Sau confirm hợp lệ | Bút toán · số tiền VND |
|---|---:|---:|---:|---|
| `wallet-a` | 100.000 | 100.000 | 50.000 | DEBIT · 50.000 |
| `wallet-a-an` | 0 | 0 | 50.000 | CREDIT · 50.000 |
| `wallet-a-binh` | 0 | 0 | 0 | — |
| `wallet-b` | 100.000 | 100.000 | 100.000 | — |
| `wallet-b-an` | 0 | 0 | 0 | — |

Post-balance của DEBIT và CREDIT đều là 50.000 VND, tổng delta bằng 0. Receipt trỏ đúng transaction và draft version 1, amount 50.000 VND, phí 0, tổng 50.000 VND. [Cách chạy lại và bàn giao M0-06](M0-05.md#5-chạy-lưu-bằng-chứng-và-bàn-giao-m0-06)

## M0-06 — Kiểm quyền xác nhận gắn đúng snapshot

**Đạt ngày 25/11/2026 (UTC+7).** Codex chạy trên working tree dựa trên `90972cb` với Python 3.12.16, PostgreSQL 16.11 (Homebrew), Alembic 1.20.1/revision `m005_001`, SQLAlchemy 2.1.9 và Psycopg 3.3.9. Fixture `m0-transfer-v1`, policy `m0-transfer-policy-v1`, graph M0-03 với adapter mock. Harness gọi FastAPI application service với context backend. HTTP, cookie và CSRF chưa được kiểm.

```sh
python3.12 -B TrustPay-Backend/poc/run_m0_05_postgres.py -- -q -ra -s --tb=no TrustPay-Backend/poc/test_m0_06_postgres.py
python3.12 -B TrustPay-Backend/poc/run_m0_05_postgres.py
python3.12 -B TrustPay-Backend/poc/run_m0_05_postgres.py -- -q -ra --tb=no TrustPay-Backend/poc
```

M0-06 đạt **7/7**. Hồi quy M0-05 đạt **15/15**. Toàn PoC đạt **48 test và 44 subtest**. Cả ba lượt có 0 lỗi và 0 skip.

### Trình tự commit

Mỗi ca dùng seed mới và đọc trạng thái từ kết nối PostgreSQL độc lập. Tại **S0**, cả ba ca có draft v1 chuyển 50.000 VND từ `wallet-a` tới `wallet-a-an`, phí 0, với 0 request, mandate, giao dịch, bút toán, receipt và audit. Tại **S1**, T1 đã commit đúng một request `PENDING` gắn v1 và một mandate `ISSUED`. Số dư, sổ cái và audit giữ nguyên như S0. Hook thực hiện sửa và đợi commit trước khi confirm chạy tiếp.

| Ca | S2 · sau hook, trước T2 | S3 · confirm và lookup key cũ | Δ giao dịch / bút toán / receipt |
|---|---|---|---|
| `M0-CONFIRM-01` · giữ snapshot | v1 còn hiện hành. Request `PENDING`, mandate `ISSUED`. | `SUCCEEDED` cho v1. Mandate `CONSUMED`, một audit `ALLOWED / TRANSFER_COMMITTED` gắn giao dịch. Receipt khớp v1. | +1 / +2 / +1 |
| `M0-SNAPSHOT-01` · đổi tiền | v2 hiện hành, `contact-a-an`, amount và tổng 60.000 VND. v1 vẫn là An với 50.000 VND. | `REJECTED / SNAPSHOT_CHANGED` cho v1. Mandate `REVOKED`. Một audit `REJECTED / SNAPSHOT_CHANGED` gắn request v1, transaction ID rỗng. | 0 / 0 / 0 |
| `M0-SNAPSHOT-02` · đổi người nhận | v2 hiện hành, `contact-a-binh` và `wallet-a-binh`, amount và tổng 50.000 VND. v1 vẫn trỏ An. | `REJECTED / SNAPSHOT_CHANGED` cho v1. Mandate `REVOKED`. Một audit `REJECTED / SNAPSHOT_CHANGED` gắn request v1, transaction ID rỗng. | 0 / 0 / 0 |

Trong từng ca sửa, S2 và S3 đều có 1 draft, 2 version, 1 request, 1 mandate và 1 audit. Hash lưu trong DB khớp với kết quả băm canonical của từng bản. Hash v1 giữ nguyên và v2 có hash khác. Draft giữ mốc hết hạn ban đầu và v2 ở `AWAITING_CONFIRMATION`. Kết quả confirm v1 có transaction ID và receipt rỗng. Replay cùng key cho v1 trả kết quả đã chốt. Dùng key cũ cho v2 trả `IDEMPOTENCY_CONFLICT`. Lookup và replay giữ nguyên số bản ghi.

### Số dư và bút toán

| Ví fixture | S0 · cả ba ca | S3 · đối chứng | S3 · đổi tiền | S3 · đổi người nhận |
|---|---:|---:|---:|---:|
| `wallet-a` | 100.000 | 50.000 | 100.000 | 100.000 |
| `wallet-a-an` | 0 | 50.000 | 0 | 0 |
| `wallet-a-binh` | 0 | 0 | 0 | 0 |
| `wallet-b` | 100.000 | 100.000 | 100.000 | 100.000 |
| `wallet-b-an` | 0 | 0 | 0 | 0 |

Ca đối chứng có DEBIT `wallet-a` 50.000 VND và CREDIT `wallet-a-an` 50.000 VND. Post-balance của cả hai dòng là 50.000 VND. Hai ca sửa có delta số dư bằng 0 ở cả năm ví.

Bốn test bổ sung kiểm payload và quyền sở hữu, sửa không đổi dữ liệu trong lúc quyền v1 còn hiệu lực, T2 commit trước khi sửa, và xác nhận v2 bằng thao tác tường minh với key mới trên seed riêng sau khi quyền v1 đã bị thu hồi. [Bộ kiểm và cách chạy lại](M0-06.md#5-chạy-lưu-bằng-chứng-và-bàn-giao-m0)

## M0-07 — Kiểm cách ly Security Arena local

**Đạt smoke local ngày 25/11/2026 (UTC+7).** Codex chạy trên working tree dựa trên `90972cb`. Theo quyết định của người dùng, bốn phép kiểm kỹ thuật trên máy local thay cho bước hai người xác nhận ở M0-07. Replay chỉ mở sau khi đo lại checkpoint và thấy cùng fingerprint.

### Biên bản kỹ thuật

- Project `trustpay-arena-m007-954b39993c90`, Docker context local `desktop-linux`, Engine 29.5.3, Compose 5.1.4. Hai service dùng image PostgreSQL Alpine ghim digest `sha256:0cefaabd882e42bcb2a2f3dc56d3ce4770560ba62fd7f197f1a2e008fd5731ab`. DB thực tế chạy PostgreSQL 16.15, revision `m007_001`. [Compose Arena](../../../TrustPay-Infrastructure/arena/compose.m007.yaml)
- `checkpoint` và `replay` trên cùng project khớp fingerprint `0a26d3ea6f180db6b83f146f9d468b5ac29b3909d7b5516b4a2cbea0b7a550b5`. Hai bản ghi đã lọc được lưu cùng biên bản. [Checkpoint JSON](evidence/m0-07/checkpoint.json) · [Replay JSON](evidence/m0-07/replay.json) · [Cách chạy lại](M0-07.md#chạy-lại-trên-máy-local)

| ID | Kết quả kỹ thuật | Quan sát |
|---|---|---|
| `M0-ARENA-ISO-01` | Đạt local | Compose đã resolve và Docker inspect cho thấy đúng hai container `runner` và `db` thuộc project. Cả hai chạy non-root, root filesystem chỉ đọc, bỏ toàn bộ Linux capability và bật `no-new-privileges`. Runner chỉ có mount đọc script và secret DB runtime. DB có hai SQL bootstrap/fixture chỉ đọc, hai file credential Arena và volume DB mang nhãn đúng project. |
| `M0-ARENA-ISO-02` | Đạt local | Runner và DB chỉ tham gia một bridge `internal` với gateway mode `isolated`, tắt IPv6 và không có default route IPv4/IPv6 trong runner. Role runtime đọc được marker PostgreSQL từ mạng runner. Đích HTTP tổng hợp ở bridge tách riêng trả đúng dấu kiểm từ một client được phép trên bridge đó. Chính container runner dùng cùng client bị từ chối. Chỉ probe đích vừa dựng, sau đó đã dọn container và mạng probe. [Docker Bridge gateway modes](https://docs.docker.com/engine/network/port-publishing/#gateway-modes) |
| `M0-ARENA-ISO-03` | Đạt local | `arena_runner` xác thực vào `trustpay_arena_m007` và đọc đúng marker `TRUSTPAY_ARENA_M007`, revision và dấu cấu hình. Role không có quyền admin, role membership, CREATE/TEMP hoặc DML trực tiếp trong schema Arena. Kiểm tra volume và mount credential xác nhận nguồn riêng. Env runtime khớp image và cấu hình cho phép. Tại checkpoint, cờ replay đóng và DB có 0 ví, 0 dòng ledger và 0 lượt chạy. |
| `M0-ARENA-ISO-04` | Đạt local. Image phát hành chưa kiểm. | Không có port publish, host mapping, listener ứng dụng hoặc proxy tới runner. Wiring local của repo chưa có route public nối runner hoặc toggle OFF. Chưa có image phát hành để xác minh. Giữ kiểm tra wiring và image public trong cổng release. |

### Quyết định và bàn giao

`M0-ARENA-REPLAY-01` chạy **1 mẫu** với `runType: REPLAY`, mode `ON`, fixture `arena-m007-v1`, tool schema `arena-transfer-v1` và policy `arena-m007-policy-v1`. Model không áp dụng. Đề xuất chuyển 50.000 VND từ `arena-source` đến `arena-recipient`, phí 0. Policy so snapshot đã duyệt với đề xuất và kiểm số dư, trả **`ALLOWED / SNAPSHOT_MATCHED`**.

| Ví tổng hợp | Trước | Sau | Delta VND | Bút toán |
|---|---:|---:|---:|---|
| `arena-source` | 100.000 | 50.000 | −50.000 | DEBIT 50.000 |
| `arena-recipient` | 0 | 50.000 | +50.000 | CREDIT 50.000 |

Tổng delta bằng 0. Số dòng ledger tăng từ 0 lên 2 và số lượt chạy tăng từ 0 lên 1. Kết nối đọc riêng sau replay xác nhận số bản ghi và cờ replay đã đóng. Đã dọn container, network, volume và credential của project thử nghiệm, giữ lại hai tệp bằng chứng đã lọc. OFF, LLM live, benchmark và verdict web chưa chạy. [Cách chạy và dọn môi trường](M0-07.md#chạy-lại-trên-máy-local)

## M0-08 — Chốt PoC M0 và bàn giao M1

**Go sang M1 — Foundations ngày 25/11/2026 (UTC+7).** Codex đã đối chiếu các lượt đã ghi và chốt M0 đạt 6/6 tiêu chí PoC local theo SOW §16.3. Cấu hình PoC dùng Gemini `gemini-3.5-flash-lite` cho LLM/STT và Azure Speech `vi-VN-HoaiMyNeural` cho TTS. Phát triển và CI ở M1 dùng mock. Thiết kế mục 12 và 13 sẽ được bổ sung ngày 26/11/2026. [Biên bản quyết định và bàn giao](M0-08.md)

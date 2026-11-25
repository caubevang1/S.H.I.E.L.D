# TrustPay AI & AgentShield

TrustPay là ví mô phỏng có trợ lý tài chính bằng tiếng Việt. Người dùng đăng ký bằng email, tự đặt mã PIN rồi dùng chữ hoặc giọng nói để chuyển tiền, thanh toán hóa đơn và lập kế hoạch chi tiêu. Số dư, danh bạ và lịch sử được lưu theo tài khoản. Giao dịch giữa hai tài khoản TrustPay cập nhật cả hai ví mô phỏng.

- Ứng dụng mở tại `/` và yêu cầu đăng nhập. Các thao tác nằm trong Trang chủ, Trợ lý AI, Giao dịch và Cài đặt.
- Tiền, hóa đơn và dịch vụ là dữ liệu mô phỏng. Phạm vi triển khai của repo là ví sandbox độc lập với MoMo và ngân hàng.
- Kịch bản tự trình diễn nằm trong [hướng dẫn kiểm thử thủ công](TrustPay-Docs/guides/MANUAL_TEST_SCENARIOS.md). Báo cáo kỹ thuật mở trực tiếp tại `/reports/arena` và `/reports/evaluation`.

## Chạy cục bộ

Từ thư mục gốc, chạy PostgreSQL và chuẩn bị schema.

```bash
docker compose -f TrustPay-Infrastructure/compose.local.yml up -d --wait
cd TrustPay-Backend
uv sync --locked
TRUSTPAY_MIGRATION_DATABASE_URL=postgresql+psycopg://trustpay_migrator:local_migrator_dev@127.0.0.1:5432/trustpay_local uv run alembic upgrade head
TRUSTPAY_DATABASE_URL=postgresql+psycopg://trustpay_runtime:local_runtime_dev@127.0.0.1:5432/trustpay_local uv run uvicorn app.main:app --port 8000
```

Trong terminal khác, chạy web bằng Node 22 và pnpm 10.22.0.

```bash
cd TrustPay-Frontend
pnpm install --frozen-lockfile
pnpm dev --hostname localhost
```

Mở [http://localhost:3000/register](http://localhost:3000/register). Cấu hình backend cục bộ mặc định dùng provider mô phỏng để chạy độc lập. Đặt `TRUSTPAY_PROVIDER_MODE=live` và cấp khóa Gemini, Azure Speech qua môi trường hoặc secret mount để sử dụng nhận dạng ý định và giọng nói từ các nhà cung cấp. [Hướng dẫn triển khai HTTPS](TrustPay-Docs/09.%20Deployment%20infrastructure.md)

## Bản đồ thư mục Monorepo

| Thư mục | Trách nhiệm | Tài liệu chuẩn |
|---|---|---|
| `TrustPay-Docs/` | Bộ đặc tả 01–15, quyết định kiến trúc và nhật ký `work/` | [README tài liệu](TrustPay-Docs/README.md) |
| `TrustPay-Contracts/` | `public-openapi.yaml` (OpenAPI 3.1) và `schemas/` (JSON Schema 2020-12) | [07. API Contracts](TrustPay-Docs/07.%20API%20contracts.md) |
| `TrustPay-Backend/` | FastAPI Modular Monolith (Python 3.12, LangGraph 1.x, AgentShield, PostgreSQL 16/Alembic) và `poc/` | [04. DB](TrustPay-Docs/04.%20Database%20design%20%26%20analysis.md) · [06. Kiến trúc](TrustPay-Docs/06.%20System%20architecture.md) · [12. Agent](TrustPay-Docs/12.%20AI%20Agent%20Design.md) · [13. Voice](TrustPay-Docs/13.%20Voice%20Interaction%20Design.md) |
| `TrustPay-Frontend/` | Next.js 16 App Router (Shadcn Fintech base, TypeScript, Tailwind CSS v4, TanStack Query) | [08. Frontend Guide](TrustPay-Docs/08.%20Frontend%20development%20guide.md) |
| `TrustPay-Infrastructure/` | Docker Compose demo, Caddy HTTPS, script backup/restore S3 và runbook AWS EC2 | [09. Deployment](TrustPay-Docs/09.%20Deployment%20infrastructure.md) |
| `TrustPay-Arena/` | *(Khởi tạo M1/M5)* Security Arena ON/OFF cục bộ cô lập, không đóng gói vào image public | [10. Security](TrustPay-Docs/10.%20Security%20Design%20%26%20Threat%20Model.md) · [11. Testing](TrustPay-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |
| `TrustPay-Datasets/` | *(Khởi tạo M1/M5)* Fixture tổng hợp, bộ đánh giá 20+10 câu tiếng Việt, 12–20 clip voice và 30+10 ca Arena | [11. Testing & Evaluation](TrustPay-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |

## Ba ranh giới không được nới

1. **Chat/voice không cấp quyền ghi tiền:** AI chỉ đọc, báo giá và đề xuất draft qua `ToolGateway`; chỉ xác nhận tường minh trên thẻ xác nhận kèm mã PIN thanh toán và kiểm soát cuối của **AgentShield** mới được ghi sổ.
2. **Mất phản hồi confirm thì tra cứu, không tự gửi lại lệnh:** Chỉ đọc `GET /api/v1/transactions/{id}` hoặc `GET /api/v1/confirmations/status?operation=<OPERATION>` với `Idempotency-Key` cũ.
3. **Security Arena chỉ chạy cục bộ sau khi chứng minh cách ly:** Không triển khai runner hay toggle Shield OFF lên web; dashboard chỉ đọc artifact tĩnh đã làm sạch `arena-report.v1.json`.

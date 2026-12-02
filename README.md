# S.H.I.E.L.D & AgentShield

> **S.H.I.E.L.D — Secure Human-In-the-loop Execution Layer for Digital payments.**

S.H.I.E.L.D là ví mô phỏng có trợ lý tài chính bằng tiếng Việt. Người dùng đăng ký bằng email, tự đặt mã PIN rồi dùng chữ hoặc giọng nói để chuyển tiền, thanh toán hóa đơn và lập kế hoạch chi tiêu. Số dư, danh bạ và lịch sử được lưu theo tài khoản. Giao dịch giữa hai tài khoản S.H.I.E.L.D cập nhật cả hai ví mô phỏng.

- Ứng dụng mở tại `/` và yêu cầu đăng nhập. Các thao tác nằm trong Trang chủ, Trợ lý AI, Giao dịch và Cài đặt.
- Tiền, hóa đơn và dịch vụ là dữ liệu mô phỏng. Phạm vi triển khai của repo là ví sandbox độc lập với MoMo và ngân hàng.
- Báo cáo kỹ thuật mở trực tiếp tại `/reports/arena` và `/reports/evaluation`.
- Tài khoản dùng thử trên bản demo: email `user@gmail.com`, mật khẩu `12345678`, mã PIN thanh toán `123456`. Tài khoản này dùng chung nên không đổi được mật khẩu và PIN.

## Chạy cục bộ

Từ thư mục gốc, chạy PostgreSQL và chuẩn bị schema.

```bash
docker compose -f SHIELD-Infrastructure/compose.local.yml up -d --wait
cd SHIELD-Backend
uv sync --locked
SHIELD_MIGRATION_DATABASE_URL=postgresql+psycopg://shield_migrator:local_migrator_dev@127.0.0.1:5432/shield_local uv run alembic upgrade head
SHIELD_DATABASE_URL=postgresql+psycopg://shield_runtime:local_runtime_dev@127.0.0.1:5432/shield_local uv run uvicorn app.main:app --port 8000
```

Trong terminal khác, chạy web bằng Node 22 và pnpm 10.22.0.

```bash
cd SHIELD-Frontend
pnpm install --frozen-lockfile
pnpm dev --hostname localhost
```

Mở [http://localhost:3000/register](http://localhost:3000/register). Cấu hình backend cục bộ mặc định dùng provider mô phỏng để chạy độc lập. Để dùng nhà cung cấp thật cho nhận dạng ý định và giọng nói, ghi vào file `.env` ở gốc repo (file này đã được gitignore; backend tự đọc khi chạy local): `SHIELD_PROVIDER_MODE=live`, `OPENAI_API_KEY`, `AZURE_SPEECH_KEY`. Mặc định dùng `gpt-6-luna` và `gpt-4o-mini-transcribe`. Muốn đổi sang Gemini dự phòng, thêm `SHIELD_AI_PROVIDER=gemini` và `GEMINI_API_KEY`, rồi khởi động lại backend. Thứ tự ưu tiên: biến môi trường > `.env` > secret mount. Bản demo (`SHIELD_ENVIRONMENT=demo`) không đọc `.env`, mà chỉ dùng biến môi trường và Docker secrets. [Hướng dẫn triển khai HTTPS](SHIELD-Docs/09.%20Deployment%20infrastructure.md)

## Bản đồ thư mục Monorepo

| Thư mục | Trách nhiệm | Tài liệu chuẩn |
|---|---|---|
| `SHIELD-Docs/` | Bộ đặc tả 01–15, quyết định kiến trúc và nhật ký `work/` | [README tài liệu](SHIELD-Docs/README.md) |
| `SHIELD-Contracts/` | `public-openapi.yaml` (OpenAPI 3.1) và `schemas/` (JSON Schema 2020-12) | [07. API Contracts](SHIELD-Docs/07.%20API%20contracts.md) |
| `SHIELD-Backend/` | FastAPI Modular Monolith (Python 3.12, LangGraph 1.x, AgentShield, PostgreSQL 16/Alembic) và `poc/` | [04. DB](SHIELD-Docs/04.%20Database%20design%20%26%20analysis.md) · [06. Kiến trúc](SHIELD-Docs/06.%20System%20architecture.md) · [12. Agent](SHIELD-Docs/12.%20AI%20Agent%20Design.md) · [13. Voice](SHIELD-Docs/13.%20Voice%20Interaction%20Design.md) |
| `SHIELD-Frontend/` | Next.js 16 App Router (Shadcn Fintech base, TypeScript, Tailwind CSS v4, TanStack Query) | [08. Frontend Guide](SHIELD-Docs/08.%20Frontend%20development%20guide.md) |
| `SHIELD-Infrastructure/` | Docker Compose demo, Caddy HTTPS, rollout EC2 kèm backup `pg_dump` lên S3 trước migration (`scripts/ec2-rollout.sh`) và runbook AWS EC2 | [09. Deployment](SHIELD-Docs/09.%20Deployment%20infrastructure.md) |
| `SHIELD-Arena/` | Security Arena ON/OFF cục bộ cô lập (`runner/replay_runner.py`, REPLAY 16 cặp từ `arena-fixtures.v2`), không đóng gói vào image public | [10. Security](SHIELD-Docs/10.%20Security%20Design%20%26%20Threat%20Model.md) · [11. Testing](SHIELD-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |
| `SHIELD-Datasets/` | Fixture tổng hợp, bộ đánh giá 20+10 câu tiếng Việt, danh mục 15 clip voice (chưa có bản ghi âm trong repo) và ca Arena (`v1` 30+10, `v2` cho REPLAY) | [11. Testing & Evaluation](SHIELD-Docs/11.%20Testing%20%26%20Evaluation%20Strategy.md) |

## Ba ranh giới không được nới

1. **Chat/voice không cấp quyền ghi tiền:** AI chỉ đọc, báo giá và đề xuất draft qua `ToolGateway`; chỉ xác nhận tường minh trên thẻ xác nhận kèm mã PIN thanh toán và kiểm soát cuối của **AgentShield** mới được ghi sổ. Ngoại lệ duy nhất là **ủy quyền tự trả hóa đơn điện (Tiered Autonomy)**: chính người dùng tạo ủy quyền trên thẻ tin cậy kèm PIN, có trần tiền và hạn dùng. Sau đó một hóa đơn nằm trọn trong phạm vi ủy quyền được trả không cần nhập lại PIN. Backend quyết định dựa trên dữ liệu DB, AI không tham gia quyết định, và mọi điều kiện không thỏa sẽ chặn giao dịch ([10 §10.6.4](SHIELD-Docs/10.%20Security%20Design%20%26%20Threat%20Model.md)).
2. **Mất phản hồi confirm thì tra cứu, không tự gửi lại lệnh:** Chỉ đọc `GET /api/v1/transactions/{id}` hoặc `GET /api/v1/confirmations/status?operation=<OPERATION>` với `Idempotency-Key` cũ.
3. **Security Arena chỉ chạy cục bộ sau khi chứng minh cách ly:** Không triển khai runner hay toggle Shield OFF lên web; dashboard chỉ đọc artifact tĩnh đã làm sạch `arena-report.v1.json`.

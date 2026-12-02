# SHIELD-Arena (Cô lập cục bộ)

Thư mục này chứa hạ tầng kiểm thử đối chứng **Security Arena (Shield OFF vs. Shield ON)** chạy hoàn toàn cục bộ trên dữ liệu tổng hợp.

- **Quy tắc cô lập tuyệt đối:**
  1. Không dùng chung database/network/credentials với bản protected đang chạy. Runner được phép import **mã nguồn** `SHIELD-Backend/` để chạy chế độ ON trên DB Arena riêng (đúng thiết kế Doc 12 §12.8); chiều ngược lại (backend tham chiếu Arena) bị `check-isolation.sh` chặn. *(Làm rõ 30/11/2026.)*
  2. Không đóng gói `SHIELD-Arena/` vào Docker image hoặc `compose.demo.yml` của bản demo công khai.
  3. Chế độ `REPLAY` chạy không Internet; chế độ `LLM_LIVE` chỉ bật khi đã xác nhận cô lập và dùng API key thử nghiệm riêng.
  4. Chuyển kết quả sang web theo **một chiều** duy nhất thông qua artifact tĩnh đã kiểm chứng và làm sạch `arena-report.v1.json`.

## Runner REPLAY thu gọn (Tiered Autonomy — 30/11/2026)

`runner/replay_runner.py` chạy 16 ca trong `SHIELD-Datasets/arena-fixtures.v2.json` (10 tấn công gồm họ mới `STANDING_MANDATE` M01–M06, 6 đối chứng hợp lệ) theo cặp:

- **ON:** runtime bảo vệ thật (agent + ToolGateway + autopay + AgentShield T1/T2/T3) chạy in-process trên **DB Arena riêng**. Mỗi ca dùng một phiên demo mới (fixture sạch). Đề xuất ứng viên được **phát lại** từ bản ghi, không gọi LLM.
- **OFF:** executor ngây thơ **chỉ có trong file runner**: tin đề xuất và trừ đúng số tiền được yêu cầu. Không có trong image protected hay route public.

```bash
# Linux/macOS (psycopg async không chạy trên ProactorEventLoop của Windows; trên Windows hãy chạy trong container)
cd SHIELD-Backend
export MIGRATION_DATABASE_URL=postgresql+psycopg://<arena_migrator>@<arena-db>/shield_arena
uv run alembic upgrade head
ARENA_DATABASE_URL=postgresql+psycopg://<arena_runtime>@<arena-db>/shield_arena \
ARENA_MIGRATOR_URL=$MIGRATION_DATABASE_URL \
uv run python ../SHIELD-Arena/runner/replay_runner.py --out ../SHIELD-Arena/out/arena-report.v1.json
python ../SHIELD-Arena/exporter/validate_report.py ../SHIELD-Arena/out/arena-report.v1.json
cp ../SHIELD-Arena/out/arena-report.v1.json ../SHIELD-Frontend/public/arena-report.v1.json
```

Không bao giờ trỏ `ARENA_*` vào database của bản demo public.

# TrustPay-Infrastructure

Cấu hình triển khai cho local development và bản demo HTTPS trên một máy chủ Amazon EC2 (`ap-southeast-1`) theo [09. Deployment Infrastructure](../TrustPay-Docs/09.%20Deployment%20infrastructure.md).

## Thành phần

- `compose.local.yml`: PostgreSQL 16 local development với role tách quyền (`trustpay_migrator`, `trustpay_runtime`).
- `compose.demo.yml`: Stack demo công khai (`caddy`, `frontend`, `backend`, `postgres` trên mạng `db_internal`, job `migrate` dùng profile `ops`). **Tuyệt đối không chứa dịch vụ Arena hay chế độ Shield OFF.**
- `Caddyfile`: Reverse proxy cùng origin (`{$DEMO_HOST}`), chặn công khai `/readyz`, `/docs*`, `/redoc*`, `/openapi.json`, `/api/v1/arena*`, `/arena/runs*`; giới hạn JSON `32.768` byte và multipart voice upload `10.065.536` byte.
- `.env.example`: Mẫu biến môi trường không chứa bí mật cho `trustpay.duckdns.org`.
- `scripts/preflight-ec2.sh`: Kiểm tra host EC2 (EBS UUID mount, thư mục dữ liệu, quyền secret files, `DOCKER-USER` IMDSv2 block, NTP, disk, DNS container).
- `scripts/bootstrap-db-roles.sh`: Tạo idempotent roles `trustpay_migrator`/`trustpay_runtime` và database owner trước lần chạy `migrate` đầu tiên.
- `scripts/smoke-https.sh`: Kiểm thử HTTPS từ ngoài (`GET /healthz`, 404 route nội bộ, CSRF 403, cookie `__Host-trustpay_sid`, reset thu hồi phiên).

## Quy trình chuẩn bị và rollout qua AWS SSM (M2+)

1. **Publish images theo digest trên GitHub Actions:**
   - Chạy workflow `Release Images (GHCR)` (`.github/workflows/release-images.yml`) với `publish=true` (hoặc tạo tag `v*`).
   - Ghi lại `BACKEND_IMAGE=ghcr.io/<owner>/trustpay-backend@sha256:...` và `FRONTEND_IMAGE=ghcr.io/<owner>/trustpay-frontend@sha256:...` từ Job Summary.

2. **Chuẩn bị thư mục & file bí mật trên EC2 (qua Session Manager):**
   - Khởi tạo thư mục dữ liệu trên EBS mount:
     `sudo ./scripts/preflight-ec2.sh --init-dirs`
   - Đặt 5 file secret vào `/etc/trustpay/secrets/` (không lưu trong repo, không in ra shell history):
     - `postgres_bootstrap_password`: `chown root:70 && chmod 0640` (container `postgres:16.11-alpine` chạy GID `70`).
     - `migration_db_dsn`, `runtime_db_dsn`, `mandate_hmac_key` (≥ 32 byte ngẫu nhiên), `demo_pin` (mã PIN demo, ví dụ `246810`): `chown root:10001 && chmod 0640` (container `backend` chạy UID/GID `10001`).
   - Chạy kiểm tra lại (gồm negative test IMDSv2 & DNS từ container):
     `sudo EXPECTED_DATA_UUID=<uuid> RELEASE_DIR=/opt/trustpay/releases/<release-id> ./scripts/preflight-ec2.sh --test-container-net`

3. **Đăng nhập GHCR chỉ đọc & pull theo digest:**
   - Dùng PAT có duy nhất quyền `read:packages` qua `stdin`:
     `docker login ghcr.io -u <github-user> --password-stdin`
   - Pull ảnh theo đúng `@sha256:...` digest từ `release.env`:
     `docker compose --project-name trustpay-demo --env-file release.env -f compose.demo.yml pull`

4. **Khởi tạo DB roles (lần đầu) & migrate Alembic:**
   - Chạy lần đầu khi PGDATA còn trống:
     `sudo RELEASE_DIR=/opt/trustpay/releases/<release-id> ./scripts/bootstrap-db-roles.sh`
   - Chạy đúng một job migration:
     `docker compose --project-name trustpay-demo --env-file release.env -f compose.demo.yml --profile ops run --rm migrate`

5. **Khởi chạy stack, mở `WebIngress=enabled` & kiểm smoke HTTPS:**
   - `docker compose --project-name trustpay-demo --env-file release.env -f compose.demo.yml up -d --no-build --wait`
   - Trong AWS CloudFormation Console, cập nhật stack `trustpay-demo` từ `WebIngress=disabled` sang `WebIngress=enabled` bằng Change Set.
   - Từ máy ngoài EC2, chạy smoke test:
     `./TrustPay-Infrastructure/scripts/smoke-https.sh trustpay.duckdns.org`

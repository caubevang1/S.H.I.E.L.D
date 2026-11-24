# TrustPay-Infrastructure

Cấu hình triển khai cho local development và bản demo HTTPS trên một máy chủ Amazon EC2 (`ap-southeast-1`) theo [09. Deployment Infrastructure](../TrustPay-Docs/09.%20Deployment%20infrastructure.md).

- `compose.local.yml`: PostgreSQL 16 local development với role tách quyền (`trustpay_migrator`, `trustpay_runtime`).
- `compose.demo.yml`: Stack demo công khai (Caddy 2.x, Next.js frontend, FastAPI backend, PostgreSQL 16 trên mạng `internal: true`, job `migrate` chạy một lần). **Tuyệt đối không chứa dịch vụ Arena hay chế độ Shield OFF.**
- `Caddyfile`: Reverse proxy cùng origin, chặn công khai `/readyz`, `/docs*`, `/redoc*`, `/openapi.json`, `/arena/runs*`, giới hạn JSON 32 KiB và multipart voice upload 10.065.536 byte.
- `.env.example`: Mẫu biến môi trường không chứa bí mật.

#!/usr/bin/env bash
set -euo pipefail

# Idempotent first-time PostgreSQL role & database bootstrap for TrustPay demo host.
# Reads DSNs locally from /etc/trustpay/secrets/* and pipes SQL via stdin without
# printing credentials to stdout or passing passwords in command arguments.

SECRETS_DIR="${SECRETS_DIR:-/etc/trustpay/secrets}"
RELEASE_DIR="${RELEASE_DIR:-$(pwd)}"
COMPOSE_FILE="${COMPOSE_FILE:-$RELEASE_DIR/compose.demo.yml}"
ENV_FILE="${ENV_FILE:-$RELEASE_DIR/release.env}"

MIGRATION_DSN_FILE="$SECRETS_DIR/migration_db_dsn"
RUNTIME_DSN_FILE="$SECRETS_DIR/runtime_db_dsn"

for f in "$MIGRATION_DSN_FILE" "$RUNTIME_DSN_FILE" "$COMPOSE_FILE" "$ENV_FILE"; do
  if [[ ! -f "$f" ]]; then
    echo "Required file not found: $f" >&2
    exit 1
  fi
done

echo "Waiting for postgres container healthcheck..."
docker compose --project-name trustpay-demo \
  --env-file "$ENV_FILE" \
  --file "$COMPOSE_FILE" \
  up -d --wait postgres

python3 - "$MIGRATION_DSN_FILE" "$RUNTIME_DSN_FILE" <<'PY' | \
docker compose --project-name trustpay-demo \
  --env-file "$ENV_FILE" \
  --file "$COMPOSE_FILE" \
  exec -T postgres psql -U trustpay_bootstrap -d postgres -v ON_ERROR_STOP=1
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

def parse_dsn(path: Path) -> tuple[str, str, str]:
    raw = path.read_text(encoding="utf-8").strip()
    normalized = raw.replace("postgresql+psycopg://", "postgresql://", 1)
    parsed = urlparse(normalized)
    user = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    db_name = parsed.path.lstrip("/")
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", user):
        raise SystemExit(f"Invalid PostgreSQL identifier for user in {path.name}")
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", db_name):
        raise SystemExit(f"Invalid PostgreSQL identifier for database in {path.name}")
    if not password:
        raise SystemExit(f"Missing password in {path.name}")
    return user, password, db_name

def sql_lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"

mig_user, mig_pw, mig_db = parse_dsn(Path(sys.argv[1]))
rt_user, rt_pw, rt_db = parse_dsn(Path(sys.argv[2]))
if mig_db != rt_db:
    raise SystemExit("migration_db_dsn and runtime_db_dsn point to different databases")

print(f"""DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {sql_lit(mig_user)}) THEN
        EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', {sql_lit(mig_user)}, {sql_lit(mig_pw)});
    ELSE
        EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', {sql_lit(mig_user)}, {sql_lit(mig_pw)});
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {sql_lit(rt_user)}) THEN
        EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', {sql_lit(rt_user)}, {sql_lit(rt_pw)});
    ELSE
        EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', {sql_lit(rt_user)}, {sql_lit(rt_pw)});
    END IF;
END
$$;

SELECT 'CREATE DATABASE ' || quote_ident({sql_lit(mig_db)}) || ' OWNER ' || quote_ident({sql_lit(mig_user)})
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = {sql_lit(mig_db)})\\gexec

\\c {mig_db}
REVOKE ALL ON DATABASE {mig_db} FROM PUBLIC;
GRANT CONNECT ON DATABASE {mig_db} TO {rt_user};
""")
PY

echo "[OK] PostgreSQL roles and database privileges initialized cleanly."

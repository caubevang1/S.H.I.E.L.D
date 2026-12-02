#!/usr/bin/env bash
set -euo pipefail

# One-command EC2 release sync & rollout script aligned with Runbook §09.6-§09.7 (run via AWS SSM as root).
# Usage:
#   ec2-rollout.sh <release_id> <backend_image_digest_ref> <frontend_image_digest_ref> [--live] [--from <prev_release_id>]

if [[ $# -lt 3 ]]; then
  echo "Usage: $0 <release_id> <backend_image@sha256:...> <frontend_image@sha256:...> [--live] [--from <prev_release_id>]" >&2
  exit 2
fi

RELEASE_ID="$1"
BACKEND_IMAGE_REF="$2"
FRONTEND_IMAGE_REF="$3"
shift 3

ENABLE_LIVE=false
PREV_RELEASE_ID=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --live)
      ENABLE_LIVE=true
      shift
      ;;
    --from)
      PREV_RELEASE_ID="${2:-}"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ ! "$BACKEND_IMAGE_REF" =~ @sha256:[a-f0-9]{64}$ ]] || [[ ! "$FRONTEND_IMAGE_REF" =~ @sha256:[a-f0-9]{64}$ ]]; then
  echo "Both image refs must use immutable @sha256:<64-hex> digests." >&2
  exit 2
fi

SRC_DIR="${SHIELD_SRC_DIR:-/opt/shield/src}"
SCRIPTS_DIR="${SHIELD_SCRIPTS_DIR:-/opt/shield/scripts}"
RELEASES_ROOT="${SHIELD_RELEASES_ROOT:-/opt/shield/releases}"
DATA_MOUNT="${SHIELD_DATA_MOUNT:-/srv/shield/data}"
BACKUP_DIR="${SHIELD_BACKUP_DIR:-${DATA_MOUNT}/backups-tmp}"
LOCK_DIR="${SHIELD_LOCK_DIR:-/tmp/shield-rollout.lock}"
DRAIN_WAIT_SECONDS="${DRAIN_WAIT_SECONDS:-5}"
BACKUP_BUCKET_URI="${BACKUP_BUCKET_URI:-}"
SKIP_GIT_SYNC="${SKIP_GIT_SYNC:-false}"

RELEASE_DIR="${RELEASES_ROOT}/${RELEASE_ID}"
ENV_FILE="${RELEASE_DIR}/release.env"

if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  echo "[FAIL] Another rollout appears to be running (lock exists at ${LOCK_DIR})." >&2
  exit 1
fi

MAINTENANCE_ACTIVE=false
ROLLOUT_SUCCEEDED=false

cleanup_on_exit() {
  local rc=$?
  rmdir "${LOCK_DIR}" 2>/dev/null || true
  if [[ $rc -ne 0 ]] || [[ "${ROLLOUT_SUCCEEDED}" != "true" ]]; then
    if [[ "${MAINTENANCE_ACTIVE}" == "true" ]]; then
      echo "[ROLLBACK/HOLD] Rollout failed (rc=${rc}). Maintenance mode is KEPT ACTIVE at ${RELEASE_DIR}/Caddyfile." >&2
      echo "[ROLLBACK/HOLD] Inspect PostgreSQL state, pre-migration backup in ${BACKUP_DIR}, and logs before any recovery per Doc 09 §09.7." >&2
    fi
    if [[ $rc -eq 0 ]]; then
      rc=1
    fi
  fi
  trap - EXIT
  exit "$rc"
}
trap cleanup_on_exit EXIT

if [[ "${SKIP_GIT_SYNC}" != "true" ]]; then
  if [[ ! -d "${SRC_DIR}/.git" ]]; then
    echo "Missing git clone at ${SRC_DIR}. Clone repo read-only with Deploy Key first." >&2
    exit 1
  fi
  echo "=== [1/9] Syncing ${SRC_DIR} ==="
  git -C "${SRC_DIR}" fetch --prune origin
  git -C "${SRC_DIR}" pull --ff-only
else
  echo "=== [1/9] Using local source tree ${SRC_DIR} (SKIP_GIT_SYNC=true) ==="
fi

echo "=== [2/9] Preparing ${RELEASE_DIR} & scripts ==="
mkdir -p "${RELEASE_DIR}" "${SCRIPTS_DIR}" "${BACKUP_DIR}"
cat "${SRC_DIR}/SHIELD-Infrastructure/compose.demo.yml" > "${RELEASE_DIR}/compose.demo.yml"
cat "${SRC_DIR}/SHIELD-Infrastructure/Caddyfile" > "${RELEASE_DIR}/Caddyfile.normal"
cat "${SRC_DIR}/SHIELD-Infrastructure/Caddyfile.maintenance" > "${RELEASE_DIR}/Caddyfile.maintenance"
if [[ ! -f "${RELEASE_DIR}/Caddyfile" ]]; then
  cat "${RELEASE_DIR}/Caddyfile.normal" > "${RELEASE_DIR}/Caddyfile"
fi
cp "${SRC_DIR}/SHIELD-Infrastructure/scripts/"*.sh "${SCRIPTS_DIR}/"
chmod +x "${SCRIPTS_DIR}/"*.sh

if [[ ! -f "${ENV_FILE}" ]]; then
  if [[ -n "${PREV_RELEASE_ID}" && -f "${RELEASES_ROOT}/${PREV_RELEASE_ID}/release.env" ]]; then
    cp "${RELEASES_ROOT}/${PREV_RELEASE_ID}/release.env" "${ENV_FILE}"
  else
    LATEST_PREV="$(find "${RELEASES_ROOT}" -mindepth 2 -maxdepth 2 -name release.env ! -path "${ENV_FILE}" | sort | tail -n 1 || true)"
    if [[ -n "${LATEST_PREV}" ]]; then
      cp "${LATEST_PREV}" "${ENV_FILE}"
    else
      cp "${SRC_DIR}/SHIELD-Infrastructure/.env.example" "${ENV_FILE}"
    fi
  fi
fi

upsert_env() {
  local key="$1"
  local val="$2"
  python3 - "$ENV_FILE" "$key" "$val" <<'PY'
import sys
from pathlib import Path

env_path = Path(sys.argv[1])
key = sys.argv[2]
val = sys.argv[3]
lines = env_path.read_text(encoding="utf-8").splitlines()
updated = False
out = []
for line in lines:
    if line.startswith(f"{key}="):
        out.append(f"{key}={val}")
        updated = True
    else:
        out.append(line)
if not updated:
    out.append(f"{key}={val}")
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

upsert_env "BACKEND_IMAGE" "${BACKEND_IMAGE_REF}"
upsert_env "FRONTEND_IMAGE" "${FRONTEND_IMAGE_REF}"
upsert_env "SHIELD_ENABLE_INTERNAL_READYZ" "true"
upsert_env "SHIELD_PUBLIC_CONFIRM_ENABLED" "true"
upsert_env "SHIELD_EXPECTED_ALEMBIC_REVISION" "0006_standing_mandates"

if [[ "${ENABLE_LIVE}" == "true" ]]; then
  upsert_env "SHIELD_PROVIDER_MODE" "live"
  upsert_env "SHIELD_AI_PROVIDER" "openai"
  upsert_env "OPENAI_LLM_MODEL" "gpt-6-luna"
  upsert_env "OPENAI_STT_MODEL" "gpt-4o-mini-transcribe"
  upsert_env "OPENAI_REASONING_EFFORT" "none"
  upsert_env "GEMINI_LLM_MODEL" "gemini-3.5-flash-lite"
  upsert_env "GEMINI_LLM_THINKING_LEVEL" "minimal"
  upsert_env "GEMINI_STT_MODEL" "gemini-4-hydrogen"
  upsert_env "GEMINI_STT_THINKING_LEVEL" "0"
  upsert_env "GEMINI_THINKING_LEVEL" ""
  upsert_env "AZURE_SPEECH_REGION" "japaneast"
  upsert_env "AZURE_TTS_VOICE" "vi-VN-HoaiMyNeural"
  upsert_env "TTS_RATE_LIMIT_MAX" "6"
  upsert_env "PROVIDER_CONCURRENCY_LIMIT" "2"
fi

echo "=== [3/9] Running preflight-ec2.sh & validating Compose/Caddy config ==="
export RELEASE_DIR
PREFLIGHT_ARGS=()
if [[ "${ENABLE_LIVE}" == "true" ]]; then
  PREFLIGHT_ARGS+=(--verify-live-secrets)
fi
bash "${SCRIPTS_DIR}/preflight-ec2.sh" ${PREFLIGHT_ARGS[@]+"${PREFLIGHT_ARGS[@]}"}

COMPOSE_CMD=(
  docker compose
  --project-name shield-demo
  --env-file "${ENV_FILE}"
  --file "${RELEASE_DIR}/compose.demo.yml"
)

"${COMPOSE_CMD[@]}" config --quiet
"${COMPOSE_CMD[@]}" run --rm --no-deps --entrypoint caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile

echo "=== [4/9] Pulling pinned images ==="
"${COMPOSE_CMD[@]}" pull backend frontend migrate

echo "=== [5/9] Enabling maintenance mode & draining (${DRAIN_WAIT_SECONDS}s) ==="
cat "${RELEASE_DIR}/Caddyfile.maintenance" > "${RELEASE_DIR}/Caddyfile"
MAINTENANCE_ACTIVE=true
if [[ -n "$("${COMPOSE_CMD[@]}" ps -q caddy 2>/dev/null || true)" ]]; then
  "${COMPOSE_CMD[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
fi
if [[ "${DRAIN_WAIT_SECONDS}" -gt 0 ]]; then
  sleep "${DRAIN_WAIT_SECONDS}"
fi

echo "=== [6/9] Stopping writer (backend) cleanly ==="
if [[ -n "$("${COMPOSE_CMD[@]}" ps -q backend 2>/dev/null || true)" ]]; then
  "${COMPOSE_CMD[@]}" stop backend
  if [[ -n "$("${COMPOSE_CMD[@]}" ps --status running -q backend 2>/dev/null || true)" ]]; then
    echo "[FAIL] Backend writer container is still running after stop!" >&2
    exit 1
  fi
fi

echo "=== [7/9] Ensuring PostgreSQL healthy & taking verified pre-migration backup ==="
"${COMPOSE_CMD[@]}" up -d --no-build --wait postgres
BACKUP_TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${BACKUP_DIR}/pre-migration-${RELEASE_ID}-${BACKUP_TS}.dump"
"${COMPOSE_CMD[@]}" exec -T postgres sh -c \
  'PGPASSWORD="$(cat /run/secrets/postgres_bootstrap_password)" pg_dump -Fc -U shield_bootstrap -d shield_demo' \
  > "${BACKUP_FILE}"
if [[ ! -s "${BACKUP_FILE}" ]]; then
  echo "[FAIL] Pre-migration backup file is empty: ${BACKUP_FILE}" >&2
  exit 1
fi
"${COMPOSE_CMD[@]}" exec -T postgres pg_restore --list < "${BACKUP_FILE}" >/dev/null
sha256sum "${BACKUP_FILE}" > "${BACKUP_FILE}.sha256" || shasum -a 256 "${BACKUP_FILE}" > "${BACKUP_FILE}.sha256"
if [[ -n "${BACKUP_BUCKET_URI}" ]]; then
  aws s3 cp "${BACKUP_FILE}" "${BACKUP_BUCKET_URI%/}/pre-migration/${RELEASE_ID}-${BACKUP_TS}.dump" --sse AES256 --only-show-errors
  rm -f "${BACKUP_FILE}"
fi

echo "=== [8/9] Running single Alembic migration job ==="
"${COMPOSE_CMD[@]}" run --rm migrate

echo "=== [9/9] Recreating stack (--no-build --wait), verifying /readyz, and lifting maintenance ==="
"${COMPOSE_CMD[@]}" up -d --no-build --wait --remove-orphans
"${COMPOSE_CMD[@]}" exec -T backend python3 -c \
  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3).read().decode())"

cat "${RELEASE_DIR}/Caddyfile.normal" > "${RELEASE_DIR}/Caddyfile"
"${COMPOSE_CMD[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
MAINTENANCE_ACTIVE=false
ROLLOUT_SUCCEEDED=true

echo "=== Rollout ${RELEASE_ID} COMPLETE (maintenance lifted after /readyz OK) ==="

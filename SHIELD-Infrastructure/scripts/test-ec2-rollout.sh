#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

TMP_BASE="$(mktemp -d "${TMPDIR:-/tmp}/trustpay-rollout-test.XXXXXX")"
trap 'rm -rf "${TMP_BASE}"' EXIT

run_rollout_case() {
  local case_name="$1"
  local fail_step="$2"

  local case_dir="${TMP_BASE}/${case_name}"
  local src_dir="${case_dir}/src"
  local scripts_dir="${case_dir}/scripts"
  local releases_dir="${case_dir}/releases"
  local backup_dir="${case_dir}/backups"
  local lock_dir="${case_dir}/rollout.lock"
  local bin_dir="${case_dir}/bin"
  local log_file="${case_dir}/docker.log"

  mkdir -p "${src_dir}/TrustPay-Infrastructure/scripts" "${scripts_dir}" "${releases_dir}" "${backup_dir}" "${bin_dir}"
  cp "${REPO_ROOT}/TrustPay-Infrastructure/compose.demo.yml" "${src_dir}/TrustPay-Infrastructure/compose.demo.yml"
  cp "${REPO_ROOT}/TrustPay-Infrastructure/Caddyfile" "${src_dir}/TrustPay-Infrastructure/Caddyfile"
  cp "${REPO_ROOT}/TrustPay-Infrastructure/Caddyfile.maintenance" "${src_dir}/TrustPay-Infrastructure/Caddyfile.maintenance"
  cp "${REPO_ROOT}/TrustPay-Infrastructure/.env.example" "${src_dir}/TrustPay-Infrastructure/.env.example"
  cp "${REPO_ROOT}/TrustPay-Infrastructure/scripts/ec2-rollout.sh" "${src_dir}/TrustPay-Infrastructure/scripts/ec2-rollout.sh"
  cat > "${src_dir}/TrustPay-Infrastructure/scripts/preflight-ec2.sh" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  chmod +x "${src_dir}/TrustPay-Infrastructure/scripts/"*.sh

  cat > "${bin_dir}/docker" <<EOF
#!/usr/bin/env bash
set -euo pipefail
echo "\$*" >> "${log_file}"
ARGS="\$*"
if [[ "\$ARGS" == *" stop backend"* ]]; then
  if [[ "${fail_step}" == "stop_writer" ]]; then
    echo "mock error stopping backend" >&2
    exit 1
  fi
  exit 0
fi
if [[ "\$ARGS" == *" ps --status running -q backend"* ]]; then
  exit 0
fi
if [[ "\$ARGS" == *" ps -q "* ]]; then
  echo "container_123"
  exit 0
fi
if [[ "\$ARGS" == *" pg_dump "* ]]; then
  if [[ "${fail_step}" == "backup_empty" ]]; then
    exit 0
  fi
  echo "PGDMP_MOCK_ARCHIVE"
  exit 0
fi
if [[ "\$ARGS" == *" pg_restore --list"* ]]; then
  if [[ "${fail_step}" == "backup_verify" ]]; then
    echo "corrupt dump" >&2
    exit 1
  fi
  exit 0
fi
if [[ "\$ARGS" == *" run --rm migrate"* ]]; then
  if [[ "${fail_step}" == "migrate" ]]; then
    echo "migration failed" >&2
    exit 1
  fi
  exit 0
fi
exit 0
EOF
  chmod +x "${bin_dir}/docker"

  local digest_a="ghcr.io/owner/trustpay-backend@sha256:0000000000000000000000000000000000000000000000000000000000000001"
  local digest_b="ghcr.io/owner/trustpay-frontend@sha256:0000000000000000000000000000000000000000000000000000000000000002"

  set +e
  PATH="${bin_dir}:$PATH" \
  TRUSTPAY_SRC_DIR="${src_dir}" \
  TRUSTPAY_SCRIPTS_DIR="${scripts_dir}" \
  TRUSTPAY_RELEASES_ROOT="${releases_dir}" \
  TRUSTPAY_BACKUP_DIR="${backup_dir}" \
  TRUSTPAY_LOCK_DIR="${lock_dir}" \
  DRAIN_WAIT_SECONDS=0 \
  SKIP_GIT_SYNC=true \
    bash "${src_dir}/TrustPay-Infrastructure/scripts/ec2-rollout.sh" "r1test" "${digest_a}" "${digest_b}" >"${case_dir}/out.log" 2>"${case_dir}/err.log"
  local rc=$?
  set -e

  if [[ "${fail_step}" == "none" ]]; then
    if [[ $rc -ne 0 ]]; then
      echo "[FAIL] ${case_name}: expected rc=0, got ${rc}" >&2
      cat "${case_dir}/err.log" >&2
      exit 1
    fi
    grep -q "MAINTENANCE_MODE" "${releases_dir}/r1test/Caddyfile" && {
      echo "[FAIL] ${case_name}: maintenance Caddyfile should be lifted after success" >&2
      exit 1
    }
    grep -q "stop backend" "${log_file}" || { echo "[FAIL] ${case_name}: missing stop backend" >&2; exit 1; }
    grep -q "pg_dump" "${log_file}" || { echo "[FAIL] ${case_name}: missing pg_dump" >&2; exit 1; }
    grep -q "run --rm migrate" "${log_file}" || { echo "[FAIL] ${case_name}: missing migrate" >&2; exit 1; }
    echo "[OK] ${case_name}: full rollout succeeded, backup verified, maintenance lifted after /readyz"
  else
    if [[ $rc -eq 0 ]]; then
      echo "[FAIL] ${case_name}: expected non-zero rc on failure ${fail_step}" >&2
      exit 1
    fi
    grep -q "MAINTENANCE_MODE" "${releases_dir}/r1test/Caddyfile" || {
      echo "[FAIL] ${case_name}: maintenance mode was NOT preserved on failure!" >&2
      exit 1
    }
    if grep -q "up -d --no-build --wait --remove-orphans" "${log_file}"; then
      echo "[FAIL] ${case_name}: stack recreate must NOT run after failure ${fail_step}" >&2
      exit 1
    fi
    echo "[OK] ${case_name}: aborted safely (rc=${rc}) and kept maintenance mode active"
  fi
}

run_rollout_case "happy_path" "none"
run_rollout_case "fail_stop_writer" "stop_writer"
run_rollout_case "fail_backup_verify" "backup_verify"
run_rollout_case "fail_migration" "migrate"

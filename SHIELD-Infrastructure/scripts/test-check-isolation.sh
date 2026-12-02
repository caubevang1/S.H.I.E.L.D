#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CHECK_SCRIPT="${SCRIPT_DIR}/check-isolation.sh"

TMP_BASE="$(mktemp -d "${TMPDIR:-/tmp}/trustpay-iso-test.XXXXXX")"
trap 'rm -rf "${TMP_BASE}"' EXIT

setup_clean_tree() {
  local dst="$1"
  mkdir -p \
    "${dst}/TrustPay-Frontend/src" \
    "${dst}/TrustPay-Backend/app" \
    "${dst}/TrustPay-Infrastructure" \
    "${dst}/TrustPay-Arena/exporter" \
    "${dst}/TrustPay-Contracts/examples" \
    "${dst}/TrustPay-Contracts/schemas"
  echo "MIT Notice" > "${dst}/TrustPay-Frontend/THIRD_PARTY_NOTICES.md"
  echo "FROM node:22-alpine" > "${dst}/TrustPay-Frontend/Dockerfile"
  echo "export const ok = true;" > "${dst}/TrustPay-Frontend/src/ok.ts"
  echo "FROM python:3.12-slim" > "${dst}/TrustPay-Backend/Dockerfile"
  echo "def ok(): return True" > "${dst}/TrustPay-Backend/app/ok.py"
  echo "name: trustpay-demo" > "${dst}/TrustPay-Infrastructure/compose.demo.yml"
  echo ":80 {}" > "${dst}/TrustPay-Infrastructure/Caddyfile"
  cp "${REPO_ROOT}/TrustPay-Arena/exporter/validate_report.py" "${dst}/TrustPay-Arena/exporter/validate_report.py"
  cp "${REPO_ROOT}/TrustPay-Contracts/examples/arena-report-empty-valid.json" "${dst}/TrustPay-Contracts/examples/arena-report-empty-valid.json"
  cp "${REPO_ROOT}/TrustPay-Contracts/schemas/arena-report.v1.schema.json" "${dst}/TrustPay-Contracts/schemas/arena-report.v1.schema.json"
}

# 1. Clean input MUST pass (exit 0)
CLEAN_DIR="${TMP_BASE}/clean"
setup_clean_tree "${CLEAN_DIR}"
bash "${CHECK_SCRIPT}" --root "${CLEAN_DIR}"

# 2. Harmless synthetic forbidden marker MUST fail (exit 1)
DIRTY_DIR="${TMP_BASE}/dirty"
setup_clean_tree "${DIRTY_DIR}"
echo "// synthetic marker /arena/runs test" >> "${DIRTY_DIR}/TrustPay-Frontend/src/ok.ts"
set +e
bash "${CHECK_SCRIPT}" --root "${DIRTY_DIR}" >/dev/null 2>&1
RC_DIRTY=$?
set -e
if [[ $RC_DIRTY -eq 0 ]]; then
  echo "[FAIL] Dirty synthetic marker unexpectedly passed isolation check" >&2
  exit 1
fi
echo "[OK] Synthetic forbidden marker failed gate as expected (rc=${RC_DIRTY})"

# 3. Missing required input directory MUST fail (exit != 0)
MISSING_DIR="${TMP_BASE}/missing"
setup_clean_tree "${MISSING_DIR}"
rm -rf "${MISSING_DIR}/TrustPay-Backend/app"
set +e
bash "${CHECK_SCRIPT}" --root "${MISSING_DIR}" >/dev/null 2>&1
RC_MISSING=$?
set -e
if [[ $RC_MISSING -eq 0 ]]; then
  echo "[FAIL] Missing required input unexpectedly passed isolation check" >&2
  exit 1
fi
echo "[OK] Missing input directory failed gate as expected (rc=${RC_MISSING})"

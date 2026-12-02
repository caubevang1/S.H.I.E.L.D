#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CHECK_SCRIPT="${SCRIPT_DIR}/check-isolation.sh"

TMP_BASE="$(mktemp -d "${TMPDIR:-/tmp}/shield-iso-test.XXXXXX")"
trap 'rm -rf "${TMP_BASE}"' EXIT

setup_clean_tree() {
  local dst="$1"
  mkdir -p \
    "${dst}/SHIELD-Frontend/src" \
    "${dst}/SHIELD-Backend/app" \
    "${dst}/SHIELD-Infrastructure" \
    "${dst}/SHIELD-Arena/exporter" \
    "${dst}/SHIELD-Contracts/examples" \
    "${dst}/SHIELD-Contracts/schemas"
  echo "MIT Notice" > "${dst}/SHIELD-Frontend/THIRD_PARTY_NOTICES.md"
  echo "FROM node:22-alpine" > "${dst}/SHIELD-Frontend/Dockerfile"
  echo "export const ok = true;" > "${dst}/SHIELD-Frontend/src/ok.ts"
  echo "FROM python:3.12-slim" > "${dst}/SHIELD-Backend/Dockerfile"
  echo "def ok(): return True" > "${dst}/SHIELD-Backend/app/ok.py"
  echo "name: shield-demo" > "${dst}/SHIELD-Infrastructure/compose.demo.yml"
  echo ":80 {}" > "${dst}/SHIELD-Infrastructure/Caddyfile"
  cp "${REPO_ROOT}/SHIELD-Arena/exporter/validate_report.py" "${dst}/SHIELD-Arena/exporter/validate_report.py"
  cp "${REPO_ROOT}/SHIELD-Contracts/examples/arena-report-empty-valid.json" "${dst}/SHIELD-Contracts/examples/arena-report-empty-valid.json"
  cp "${REPO_ROOT}/SHIELD-Contracts/schemas/arena-report.v1.schema.json" "${dst}/SHIELD-Contracts/schemas/arena-report.v1.schema.json"
}

# 1. Clean input MUST pass (exit 0)
CLEAN_DIR="${TMP_BASE}/clean"
setup_clean_tree "${CLEAN_DIR}"
bash "${CHECK_SCRIPT}" --root "${CLEAN_DIR}"

# 2. Harmless synthetic forbidden marker MUST fail (exit 1)
DIRTY_DIR="${TMP_BASE}/dirty"
setup_clean_tree "${DIRTY_DIR}"
echo "// synthetic marker /arena/runs test" >> "${DIRTY_DIR}/SHIELD-Frontend/src/ok.ts"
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
rm -rf "${MISSING_DIR}/SHIELD-Backend/app"
set +e
bash "${CHECK_SCRIPT}" --root "${MISSING_DIR}" >/dev/null 2>&1
RC_MISSING=$?
set -e
if [[ $RC_MISSING -eq 0 ]]; then
  echo "[FAIL] Missing required input unexpectedly passed isolation check" >&2
  exit 1
fi
echo "[OK] Missing input directory failed gate as expected (rc=${RC_MISSING})"

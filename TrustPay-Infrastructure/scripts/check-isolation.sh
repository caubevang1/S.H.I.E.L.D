#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root)
      REPO_ROOT="${2:?--root requires a directory}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--root <repo_root>]" >&2
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

REQUIRED_FILES=(
  "TrustPay-Frontend/THIRD_PARTY_NOTICES.md"
  "TrustPay-Backend/Dockerfile"
  "TrustPay-Infrastructure/compose.demo.yml"
  "TrustPay-Infrastructure/Caddyfile"
  "TrustPay-Frontend/Dockerfile"
  "TrustPay-Arena/exporter/validate_report.py"
  "TrustPay-Contracts/examples/arena-report-empty-valid.json"
  "TrustPay-Contracts/schemas/arena-report.v1.schema.json"
)

REQUIRED_DIRS=(
  "TrustPay-Backend/app"
  "TrustPay-Frontend/src"
)

for rel in "${REQUIRED_FILES[@]}"; do
  target="${REPO_ROOT}/${rel}"
  if [[ ! -f "$target" || ! -r "$target" ]]; then
    echo "[FAIL] Missing or unreadable required file: ${target}" >&2
    exit 2
  fi
done

for rel in "${REQUIRED_DIRS[@]}"; do
  target="${REPO_ROOT}/${rel}"
  if [[ ! -d "$target" || ! -r "$target" ]]; then
    echo "[FAIL] Missing or unreadable required directory: ${target}" >&2
    exit 2
  fi
done

if [[ -d "${REPO_ROOT}/frontend" || -d "${REPO_ROOT}/backend" ]]; then
  echo "[FAIL] Legacy top-level frontend/ or backend/ directory must not exist" >&2
  exit 1
fi

if [[ -d "${REPO_ROOT}/.git" ]] && git -C "${REPO_ROOT}" ls-files --error-unmatch .env >/dev/null 2>&1; then
  echo "[FAIL] .env must never be tracked by git" >&2
  exit 1
fi

SCAN_TARGETS=(
  "${REPO_ROOT}/TrustPay-Backend/app"
  "${REPO_ROOT}/TrustPay-Backend/Dockerfile"
  "${REPO_ROOT}/TrustPay-Infrastructure/compose.demo.yml"
  "${REPO_ROOT}/TrustPay-Frontend/src"
  "${REPO_ROOT}/TrustPay-Frontend/Dockerfile"
)

FORBIDDEN_REGEX="TrustPay-Arena|trustpay_arena|shield_off|SHIELD_OFF|/arena/runs|@clerk"

set +e
grep -rnE "${FORBIDDEN_REGEX}" "${SCAN_TARGETS[@]}"
GREP_RC=$?
set -e

if [[ $GREP_RC -eq 0 ]]; then
  echo "[FAIL] Forbidden Arena/OFF/Clerk marker detected in public targets" >&2
  exit 1
elif [[ $GREP_RC -gt 1 ]]; then
  echo "[FAIL] Error executing isolation scan (grep exit code ${GREP_RC})" >&2
  exit 2
fi

set +e
grep -nE "TrustPay-Arena|trustpay_arena|shield_off|SHIELD_OFF|@clerk" "${REPO_ROOT}/TrustPay-Infrastructure/Caddyfile"
CADDY_RC=$?
set -e
if [[ $CADDY_RC -eq 0 ]]; then
  echo "[FAIL] Forbidden Arena/OFF/Clerk marker detected in Caddyfile" >&2
  exit 1
elif [[ $CADDY_RC -gt 1 ]]; then
  echo "[FAIL] Error scanning Caddyfile (grep exit code ${CADDY_RC})" >&2
  exit 2
fi

REPORT_ARTIFACT="${REPO_ROOT}/TrustPay-Frontend/public/arena-report.v1.json"
if [[ -e "${REPORT_ARTIFACT}" ]]; then
  if command -v uv >/dev/null 2>&1 && [[ -f "${REPO_ROOT}/TrustPay-Arena/pyproject.toml" ]]; then
    uv run --project "${REPO_ROOT}/TrustPay-Arena" python \
      "${REPO_ROOT}/TrustPay-Arena/exporter/validate_report.py" "${REPORT_ARTIFACT}"
  elif command -v python3 >/dev/null 2>&1; then
    python3 "${REPO_ROOT}/TrustPay-Arena/exporter/validate_report.py" "${REPORT_ARTIFACT}"
  else
    echo "[FAIL] Cannot validate ${REPORT_ARTIFACT}: missing uv/python3" >&2
    exit 2
  fi
fi

echo "[OK] Public isolation gate passed for ${REPO_ROOT}"

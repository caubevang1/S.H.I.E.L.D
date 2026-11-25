#!/usr/bin/env bash
set -euo pipefail

# External HTTPS smoke check against public Caddy origin (Doc 09 §09.6 / Day 2 §6).
# Usage: ./smoke-https.sh [DEMO_HOST]

DEMO_HOST="${1:-${DEMO_HOST:-trustpay.duckdns.org}}"
BASE_URL="https://${DEMO_HOST}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

pass() { printf '[OK]   %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; exit 1; }

echo "=== TrustPay External HTTPS Smoke: $BASE_URL ==="

# 1. /healthz 200 + Cache-Control: no-store
HEALTH_HEADERS="$TMP_DIR/health.hdr"
HEALTH_CODE="$(curl -sS --max-time 10 -D "$HEALTH_HEADERS" -o "$TMP_DIR/health.body" -w '%{http_code}' "$BASE_URL/healthz")"
[[ "$HEALTH_CODE" == "200" ]] || fail "/healthz returned HTTP $HEALTH_CODE (expected 200)"
grep -qi '^cache-control:.*no-store' "$HEALTH_HEADERS" || fail "/healthz missing Cache-Control: no-store"
pass "GET /healthz -> 200 with Cache-Control: no-store"

# 2. Internal, docs, and Arena paths must return 404
for blocked_path in /readyz /docs /redoc /openapi.json /api/v1/arena/runs /arena/runs; do
  CODE="$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$BASE_URL$blocked_path")"
  [[ "$CODE" == "404" ]] || fail "$blocked_path returned HTTP $CODE (expected 404)"
  pass "Blocked path $blocked_path -> 404"
done

# 3. CSRF rejection on mismatched Origin
CSRF_CODE="$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' \
  -X POST \
  -H "Origin: https://evil.example" \
  -H "X-TrustPay-Request: web" \
  "$BASE_URL/api/v1/demo/sessions")"
[[ "$CSRF_CODE" == "403" ]] || fail "Bad Origin CSRF probe returned HTTP $CSRF_CODE (expected 403)"
pass "CSRF bad Origin probe -> 403"

# 4. Create demo session & verify __Host-trustpay_sid cookie attributes (without printing value)
SESS_HEADERS="$TMP_DIR/sess.hdr"
SESS_CODE="$(curl -sS --max-time 10 -D "$SESS_HEADERS" -c "$TMP_DIR/cookies1.txt" -o "$TMP_DIR/sess.json" -w '%{http_code}' \
  -X POST \
  -H "Origin: $BASE_URL" \
  -H "X-TrustPay-Request: web" \
  "$BASE_URL/api/v1/demo/sessions")"
[[ "$SESS_CODE" == "201" ]] || fail "POST /api/v1/demo/sessions returned HTTP $SESS_CODE (expected 201)"

COOKIE_LINE="$(grep -i '^set-cookie:.*__Host-trustpay_sid=' "$SESS_HEADERS" | head -n 1 || true)"
[[ -n "$COOKIE_LINE" ]] || fail "Missing __Host-trustpay_sid Set-Cookie header"
echo "$COOKIE_LINE" | grep -qi 'Secure' || fail "Cookie missing Secure flag"
echo "$COOKIE_LINE" | grep -qi 'HttpOnly' || fail "Cookie missing HttpOnly flag"
echo "$COOKIE_LINE" | grep -qi 'SameSite=Lax' || fail "Cookie missing SameSite=Lax"
echo "$COOKIE_LINE" | grep -qi 'Path=/' || fail "Cookie missing Path=/"
if echo "$COOKIE_LINE" | grep -qiE '(^|;)\s*Domain='; then
  fail "Cookie unexpectedly sets Domain= on __Host- cookie"
fi
pass "POST /api/v1/demo/sessions -> 201 (__Host-trustpay_sid flags verified)"

# 5. Authenticated read checks
WALLET_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -o "$TMP_DIR/wallet.json" -w '%{http_code}' "$BASE_URL/api/v1/wallet")"
[[ "$WALLET_CODE" == "200" ]] || fail "GET /api/v1/wallet returned HTTP $WALLET_CODE (expected 200)"
python3 - "$TMP_DIR/wallet.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
bal = data.get("data", {}).get("balanceVnd")
assert bal == 10_000_000, f"Unexpected initial wallet balanceVnd: {bal}"
PY
pass "GET /api/v1/wallet -> 200 (balanceVnd=10000000)"

CONTACTS_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/contacts")"
[[ "$CONTACTS_CODE" == "200" ]] || fail "GET /api/v1/contacts returned HTTP $CONTACTS_CODE (expected 200)"
pass "GET /api/v1/contacts -> 200"

TX_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/transactions")"
[[ "$TX_CODE" == "200" ]] || fail "GET /api/v1/transactions returned HTTP $TX_CODE (expected 200)"
pass "GET /api/v1/transactions -> 200"

SEC_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/security/events")"
[[ "$SEC_CODE" == "200" ]] || fail "GET /api/v1/security/events returned HTTP $SEC_CODE (expected 200)"
pass "GET /api/v1/security/events -> 200"

# 6. Reset session & verify old cookie revocation
RESET_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -c "$TMP_DIR/cookies2.txt" -o /dev/null -w '%{http_code}' \
  -X POST \
  -H "Origin: $BASE_URL" \
  -H "X-TrustPay-Request: web" \
  "$BASE_URL/api/v1/demo/reset")"
[[ "$RESET_CODE" == "200" ]] || fail "POST /api/v1/demo/reset returned HTTP $RESET_CODE (expected 200)"

OLD_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies1.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/wallet")"
[[ "$OLD_CODE" == "401" ]] || fail "Revoked old cookie still returned HTTP $OLD_CODE (expected 401)"
NEW_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/wallet")"
[[ "$NEW_CODE" == "200" ]] || fail "Rotated new cookie returned HTTP $NEW_CODE (expected 200)"
pass "POST /api/v1/demo/reset -> 200 (old cookie 401, new cookie 200)"

echo "=== All HTTPS smoke checks PASSED ==="

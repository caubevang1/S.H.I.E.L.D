#!/usr/bin/env bash
set -euo pipefail

# External HTTPS smoke check against public Caddy origin (Doc 09 §09.6 / Day 2–4).
# Usage: ./smoke-https.sh [--verify-confirm] [DEMO_HOST]

VERIFY_CONFIRM=false
if [[ "${1:-}" == "--verify-confirm" ]]; then
  VERIFY_CONFIRM=true
  shift
fi

DEMO_HOST="${1:-${DEMO_HOST:-trustpay.duckdns.org}}"
DEMO_PIN="${DEMO_PIN:-246810}"
BASE_URL="https://${DEMO_HOST}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

pass() { printf '[OK]   %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; exit 1; }

echo "=== TrustPay External HTTPS Smoke: $BASE_URL (verify_confirm=$VERIFY_CONFIRM) ==="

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

if [[ "$VERIFY_CONFIRM" == "true" ]]; then
  # 7. Gate M3 live confirm (mock) + cross-session BOLA verification
  CONV_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/conv.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" \
    "$BASE_URL/api/v1/conversations")"
  [[ "$CONV_CODE" == "201" ]] || fail "POST /api/v1/conversations returned HTTP $CONV_CODE"
  CONV_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data"]["conversationId"])' "$TMP_DIR/conv.json")"

  TURN_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/turn.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d '{"text":"Chuyển cho mẹ 500 nghìn"}' \
    "$BASE_URL/api/v1/conversations/$CONV_ID/messages")"
  [[ "$TURN_CODE" == "200" ]] || fail "POST turn returned HTTP $TURN_CODE"
  DRAFT_ID="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; assert d["outcome"]=="DRAFT_READY"; print(d["draftId"])' "$TMP_DIR/turn.json")"
  pass "Live draft created ($DRAFT_ID)"

  # Wrong PIN blocked 403
  BAD_PIN_KEY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  BAD_PIN_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o /dev/null -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -H "Idempotency-Key: $BAD_PIN_KEY" \
    -d '{"expectedVersion":1,"demoPin":"000000"}' \
    "$BASE_URL/api/v1/drafts/$DRAFT_ID/confirm")"
  [[ "$BAD_PIN_CODE" == "403" ]] || fail "Wrong PIN returned HTTP $BAD_PIN_CODE (expected 403)"
  pass "Wrong PIN blocked -> 403 DEMO_PIN_INVALID"

  # Valid PIN + Idempotency-Key -> 200 SUCCEEDED + balance 9,500,000
  IDEM_KEY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  CONF_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/conf.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -H "Idempotency-Key: $IDEM_KEY" \
    -d "{\"expectedVersion\":1,\"demoPin\":\"$DEMO_PIN\"}" \
    "$BASE_URL/api/v1/drafts/$DRAFT_ID/confirm")"
  [[ "$CONF_CODE" == "200" ]] || fail "Valid confirm returned HTTP $CONF_CODE (expected 200)"
  TX_ID="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; assert d["status"]=="SUCCEEDED"; print(d["transactionId"])' "$TMP_DIR/conf.json")"

  # Replay returns same transactionId
  REPLAY_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/replay.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -H "Idempotency-Key: $IDEM_KEY" \
    -d "{\"expectedVersion\":1,\"demoPin\":\"$DEMO_PIN\"}" \
    "$BASE_URL/api/v1/drafts/$DRAFT_ID/confirm")"
  [[ "$REPLAY_CODE" == "200" ]] || fail "Replay confirm returned HTTP $REPLAY_CODE"
  python3 - "$TMP_DIR/replay.json" "$TX_ID" <<'PY'
import json, sys
assert json.load(open(sys.argv[1]))["data"]["transactionId"] == sys.argv[2]
PY

  curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/wallet_after.json" "$BASE_URL/api/v1/wallet" >/dev/null
  python3 - "$TMP_DIR/wallet_after.json" <<'PY'
import json, sys
bal = json.load(open(sys.argv[1]))["data"]["balanceVnd"]
assert bal == 9_500_000, f"Unexpected post-confirm wallet balanceVnd: {bal}"
PY
  pass "POST /confirm -> 200 SUCCEEDED + idempotent replay + balance 9500000"

  # Second independent session cannot read A's draft or transaction
  SESS_B_CODE="$(curl -sS --max-time 10 -c "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" "$BASE_URL/api/v1/demo/sessions")"
  [[ "$SESS_B_CODE" == "201" ]] || fail "Session B creation returned HTTP $SESS_B_CODE"
  BOLA_D="$(curl -sS --max-time 10 -b "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/drafts/$DRAFT_ID")"
  BOLA_T="$(curl -sS --max-time 10 -b "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/transactions/$TX_ID")"
  [[ "$BOLA_D" == "404" && "$BOLA_T" == "404" ]] || fail "Cross-session BOLA failed ($BOLA_D / $BOLA_T)"
  pass "Cross-session BOLA isolation verified -> 404"
fi

echo "=== All HTTPS smoke checks PASSED ==="

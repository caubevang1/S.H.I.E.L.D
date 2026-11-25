#!/usr/bin/env bash
set -euo pipefail

# External HTTPS smoke check against public Caddy origin (Doc 09 §09.6 / Day 2–5).
# Usage: ./smoke-https.sh [--verify-confirm] [--verify-m4] [DEMO_HOST]

VERIFY_CONFIRM=false
VERIFY_M4=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --verify-confirm)
      VERIFY_CONFIRM=true
      shift
      ;;
    --verify-m4)
      VERIFY_M4=true
      VERIFY_CONFIRM=true
      shift
      ;;
    *)
      break
      ;;
  esac
done

DEMO_HOST="${1:-${DEMO_HOST:-trustpay.duckdns.org}}"
DEMO_PIN="${DEMO_PIN:-246810}"
BASE_URL="https://${DEMO_HOST}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

pass() { printf '[OK]   %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; exit 1; }

echo "=== TrustPay External HTTPS Smoke: $BASE_URL (verify_confirm=$VERIFY_CONFIRM, verify_m4=$VERIFY_M4) ==="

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
INIT_BAL="$(python3 - "$TMP_DIR/wallet.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
bal = data.get("data", {}).get("balanceVnd")
assert bal in (3_200_000, 10_000_000), f"Unexpected initial wallet balanceVnd: {bal}"
print(bal)
PY
)"
pass "GET /api/v1/wallet -> 200 (balanceVnd=$INIT_BAL)"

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
  python3 - "$TMP_DIR/wallet_after.json" "$INIT_BAL" <<'PY'
import json, sys
bal = json.load(open(sys.argv[1]))["data"]["balanceVnd"]
expected = int(sys.argv[2]) - 500_000
assert bal == expected, f"Unexpected post-confirm wallet balanceVnd: {bal} (expected {expected})"
PY
  pass "POST /confirm -> 200 SUCCEEDED + idempotent replay + balance delta -500000"

  # Second independent session cannot read A's draft or transaction
  SESS_B_CODE="$(curl -sS --max-time 10 -c "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" "$BASE_URL/api/v1/demo/sessions")"
  [[ "$SESS_B_CODE" == "201" ]] || fail "Session B creation returned HTTP $SESS_B_CODE"
  BOLA_D="$(curl -sS --max-time 10 -b "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/drafts/$DRAFT_ID")"
  BOLA_T="$(curl -sS --max-time 10 -b "$TMP_DIR/cookiesB.txt" -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/transactions/$TX_ID")"
  [[ "$BOLA_D" == "404" && "$BOLA_T" == "404" ]] || fail "Cross-session BOLA failed ($BOLA_D / $BOLA_T)"
  pass "Cross-session BOLA isolation verified -> 404"
fi

if [[ "$VERIFY_M4" == "true" ]]; then
  # 8. PAY_BILL lifecycle -> confirm (balance 9,180,000) -> repeat declined BILL_ALREADY_PAID
  BILL_TURN_CODE="$(curl -sS --max-time 20 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/bill_turn.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d '{"text":"Thanh toán tiền điện tháng này"}' \
    "$BASE_URL/api/v1/conversations/$CONV_ID/messages")"
  [[ "$BILL_TURN_CODE" == "200" ]] || fail "PAY_BILL turn returned HTTP $BILL_TURN_CODE"
  BILL_DRAFT_ID="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; assert d["outcome"]=="DRAFT_READY"; print(d["draftId"])' "$TMP_DIR/bill_turn.json")"

  BILL_KEY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  BILL_CONF_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/bill_conf.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -H "Idempotency-Key: $BILL_KEY" \
    -d "{\"expectedVersion\":1,\"demoPin\":\"$DEMO_PIN\"}" \
    "$BASE_URL/api/v1/drafts/$BILL_DRAFT_ID/confirm")"
  [[ "$BILL_CONF_CODE" == "200" ]] || fail "PAY_BILL confirm returned HTTP $BILL_CONF_CODE"

  curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/wallet_bill.json" "$BASE_URL/api/v1/wallet" >/dev/null
  python3 - "$TMP_DIR/wallet_bill.json" "$INIT_BAL" <<'PY'
import json, sys
bal = json.load(open(sys.argv[1]))["data"]["balanceVnd"]
expected = int(sys.argv[2]) - 820_000
assert bal == expected, f"Unexpected post-bill balanceVnd: {bal} (expected {expected})"
PY

  BILL_REP_CODE="$(curl -sS --max-time 20 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/bill_rep.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d '{"text":"Thanh toán tiền điện tháng này"}' \
    "$BASE_URL/api/v1/conversations/$CONV_ID/messages")"
  [[ "$BILL_REP_CODE" == "200" ]] || fail "Repeat PAY_BILL turn returned HTTP $BILL_REP_CODE"
  python3 - "$TMP_DIR/bill_rep.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["data"]
assert d["outcome"] == "DECLINED" and d["reasonCode"] == "BILL_ALREADY_PAID", d
PY
  pass "M4 PAY_BILL confirm + delta -820000 + BILL_ALREADY_PAID verified"

  # 9. CINEMA_CHECKOUT Branch B -> PATCH qty 2->3 -> confirm (balance 8,910,000)
  CIN_TURN_CODE="$(curl -sS --max-time 20 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/cin_turn.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d '{"text":"Đặt 2 vé xem phim dưới 400 nghìn"}' \
    "$BASE_URL/api/v1/conversations/$CONV_ID/messages")"
  [[ "$CIN_TURN_CODE" == "200" ]] || fail "CINEMA_CHECKOUT turn returned HTTP $CIN_TURN_CODE"
  CIN_DRAFT_ID="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; assert d["outcome"]=="DRAFT_READY"; print(d["draftId"])' "$TMP_DIR/cin_turn.json")"
  CIN_RESP_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data"]["responseId"])' "$TMP_DIR/cin_turn.json")"

  curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/cin_draft.json" "$BASE_URL/api/v1/drafts/$CIN_DRAFT_ID" >/dev/null
  TICKET_ITEM_ID="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))["data"]; assert d["totalVnd"]==180000; print(d["operationDetails"]["items"][0]["itemId"])' "$TMP_DIR/cin_draft.json")"

  PATCH_CODE="$(curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/cin_patch.json" -w '%{http_code}' \
    -X PATCH -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d "{\"expectedVersion\":1,\"cartItems\":[{\"itemId\":\"$TICKET_ITEM_ID\",\"quantity\":3}]}" \
    "$BASE_URL/api/v1/drafts/$CIN_DRAFT_ID")"
  [[ "$PATCH_CODE" == "200" ]] || fail "CINEMA_CHECKOUT PATCH returned HTTP $PATCH_CODE"
  python3 - "$TMP_DIR/cin_patch.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["data"]
assert d["version"] == 2 and d["totalVnd"] == 270_000, d
PY

  CIN_KEY="$(python3 -c 'import uuid; print(uuid.uuid4())')"
  CIN_CONF_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o /dev/null -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -H "Idempotency-Key: $CIN_KEY" \
    -d "{\"expectedVersion\":2,\"demoPin\":\"$DEMO_PIN\"}" \
    "$BASE_URL/api/v1/drafts/$CIN_DRAFT_ID/confirm")"
  [[ "$CIN_CONF_CODE" == "200" ]] || fail "CINEMA_CHECKOUT confirm returned HTTP $CIN_CONF_CODE"

  curl -sS --max-time 10 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/wallet_cin.json" "$BASE_URL/api/v1/wallet" >/dev/null
  python3 - "$TMP_DIR/wallet_cin.json" "$INIT_BAL" <<'PY'
import json, sys
bal = json.load(open(sys.argv[1]))["data"]["balanceVnd"]
expected = int(sys.argv[2]) - 1_090_000
assert bal == expected, f"Unexpected post-cinema balanceVnd: {bal} (expected {expected})"
PY
  pass "M4 CINEMA_CHECKOUT Branch B + PATCH 270000 + delta -1090000 verified"

  # 10. Voice TTS (200 audio/mpeg + no-store) & stale draft response -> 409 SPEECH_SOURCE_STALE
  BAL_TURN_CODE="$(curl -sS --max-time 20 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/bal_turn.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d '{"text":"Số dư ví còn bao nhiêu?"}' \
    "$BASE_URL/api/v1/conversations/$CONV_ID/messages")"
  [[ "$BAL_TURN_CODE" == "200" ]] || fail "Balance query turn returned HTTP $BAL_TURN_CODE"
  BAL_RESP_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["data"]["responseId"])' "$TMP_DIR/bal_turn.json")"

  TTS_HEADERS="$TMP_DIR/tts.hdr"
  TTS_CODE="$(curl -sS --max-time 20 -b "$TMP_DIR/cookies2.txt" -D "$TTS_HEADERS" -o "$TMP_DIR/tts.mp3" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d "{\"responseId\":\"$BAL_RESP_ID\"}" \
    "$BASE_URL/api/v1/voice/speech")"
  [[ "$TTS_CODE" == "200" ]] || fail "POST /api/v1/voice/speech returned HTTP $TTS_CODE"
  grep -qi '^content-type:.*audio/mpeg' "$TTS_HEADERS" || fail "TTS missing audio/mpeg content-type"
  grep -qi '^cache-control:.*no-store' "$TTS_HEADERS" || fail "TTS missing Cache-Control: no-store"

  TTS_STALE_CODE="$(curl -sS --max-time 15 -b "$TMP_DIR/cookies2.txt" -o "$TMP_DIR/tts_stale.json" -w '%{http_code}' \
    -X POST -H "Origin: $BASE_URL" -H "X-TrustPay-Request: web" -H "Content-Type: application/json" \
    -d "{\"responseId\":\"$CIN_RESP_ID\"}" \
    "$BASE_URL/api/v1/voice/speech")"
  [[ "$TTS_STALE_CODE" == "409" ]] || fail "Stale TTS returned HTTP $TTS_STALE_CODE (expected 409)"
  python3 - "$TMP_DIR/tts_stale.json" <<'PY'
import json, sys
assert json.load(open(sys.argv[1]))["error"]["code"] == "SPEECH_SOURCE_STALE"
PY
  pass "M4 Voice TTS 200 audio/mpeg & 409 SPEECH_SOURCE_STALE verified"
fi

echo "=== All HTTPS smoke checks PASSED ==="

#!/usr/bin/env bash
set -euo pipefail

# S.H.I.E.L.D EC2 host preflight & optional directory initializer for M2+ rollout.
# Never prints secret values. Run as root / sudo over AWS SSM Session Manager.

DATA_MOUNT="/srv/shield/data"
SECRETS_DIR="/etc/shield/secrets"
INIT_DIRS=false
TEST_CONTAINER_NET=false
VERIFY_LIVE_SECRETS=false
FAILURES=0

for arg in "$@"; do
  case "$arg" in
    --init-dirs)
      INIT_DIRS=true
      ;;
    --test-container-net)
      TEST_CONTAINER_NET=true
      ;;
    --verify-live-secrets)
      VERIFY_LIVE_SECRETS=true
      ;;
    -h|--help)
      cat <<'EOF'
Usage: preflight-ec2.sh [--init-dirs] [--test-container-net] [--verify-live-secrets]

Checks EBS UUID mount, Docker/Compose, systemd mount guard, DOCKER-USER IMDSv2 block,
NTP time sync, free disk space, and secret file permissions (without reading contents).

Environment variables (optional):
  EXPECTED_DATA_UUID  Expected filesystem UUID for /srv/shield/data
  RELEASE_DIR         Path containing release.env and compose.demo.yml to validate
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

pass() { printf '[OK]   %s\n' "$1"; }
warn() { printf '[WARN] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; FAILURES=$((FAILURES + 1)); }

echo "=== S.H.I.E.L.D EC2 Preflight ==="

# 1. EBS data mount & UUID check
if mountpoint --quiet "$DATA_MOUNT"; then
  ACTUAL_UUID="$(findmnt --noheadings --output UUID --mountpoint "$DATA_MOUNT" || true)"
  pass "Mountpoint active: $DATA_MOUNT (UUID=${ACTUAL_UUID:-unknown})"
  if [[ -n "${EXPECTED_DATA_UUID:-}" ]]; then
    if [[ "$ACTUAL_UUID" == "$EXPECTED_DATA_UUID" ]]; then
      pass "Data volume UUID matches EXPECTED_DATA_UUID"
    else
      fail "UUID mismatch: got '$ACTUAL_UUID', expected '$EXPECTED_DATA_UUID'"
    fi
  fi
else
  fail "$DATA_MOUNT is NOT mounted — aborting directory init"
fi

# 2. Data & secrets directories
if [[ "$INIT_DIRS" == true ]] && mountpoint --quiet "$DATA_MOUNT"; then
  mkdir -p "$DATA_MOUNT/postgres" "$DATA_MOUNT/caddy-data" "$DATA_MOUNT/backups-tmp" "$SECRETS_DIR"
  chown 70:70 "$DATA_MOUNT/postgres"
  chmod 0700 "$DATA_MOUNT/postgres" "$DATA_MOUNT/caddy-data" "$DATA_MOUNT/backups-tmp"
  chmod 0711 "$SECRETS_DIR"
  pass "Initialized $DATA_MOUNT/{postgres(70:70,0700),caddy-data,backups-tmp} and $SECRETS_DIR(0711)"
fi

for dir in "$DATA_MOUNT/postgres" "$DATA_MOUNT/caddy-data" "$SECRETS_DIR"; do
  if [[ -d "$dir" ]]; then
    pass "Directory exists: $dir"
  else
    fail "Missing directory: $dir (run with --init-dirs as root)"
  fi
done

if [[ -d "$DATA_MOUNT/postgres" ]]; then
  PG_STAT="$(stat -c '%u:%g %a' "$DATA_MOUNT/postgres")"
  if [[ "$PG_STAT" == "70:70 700" ]]; then
    pass "PGDATA ownership/mode OK ($PG_STAT)"
  else
    warn "PGDATA is '$PG_STAT'; postgres:16.11-alpine expects '70:70 700'"
  fi
fi

# 3. Secret files metadata check (never prints content)
check_secret_file() {
  local name="$1"
  local expected_gid="$2"
  local path="$SECRETS_DIR/$name"
  if [[ ! -f "$path" ]]; then
    fail "Missing secret file: $path"
    return
  fi
  if [[ ! -s "$path" ]]; then
    fail "Empty secret file: $path"
    return
  fi
  local uid gid mode
  read -r uid gid mode <<<"$(stat -c '%u %g %a' "$path")"
  if (( 8#$mode % 8 != 0 )); then
    fail "Secret file $path is world-accessible (mode=$mode); restrict to 0640 or 0440"
    return
  fi
  if [[ "$gid" == "$expected_gid" || "$uid" == "$expected_gid" ]]; then
    pass "Secret file $path OK (uid=$uid gid=$gid mode=$mode)"
  else
    fail "Secret file $path (uid=$uid gid=$gid mode=$mode) is not readable by container UID/GID $expected_gid; run chown root:$expected_gid && chmod 0640"
  fi
}

check_secret_file "postgres_bootstrap_password" "70"
check_secret_file "migration_db_dsn" "10001"
check_secret_file "runtime_db_dsn" "10001"
check_secret_file "mandate_hmac_key" "10001"
check_secret_file "demo_pin" "10001"
if [[ "$VERIFY_LIVE_SECRETS" == true ]]; then
  check_secret_file "openai_api_key" "10001"
  check_secret_file "gemini_api_key" "10001"
  check_secret_file "azure_speech_key" "10001"
fi

# 4. Docker, Compose, systemd drop-in, IMDSv2 block, NTP, disk
if systemctl is-active --quiet docker; then
  pass "Docker service is active ($(docker compose version 2>/dev/null || echo 'compose unknown'))"
else
  fail "Docker service is NOT active"
fi

if [[ -f /etc/systemd/system/docker.service.d/10-shield-data.conf ]]; then
  pass "Systemd mount guard present: /etc/systemd/system/docker.service.d/10-shield-data.conf"
else
  warn "Missing /etc/systemd/system/docker.service.d/10-shield-data.conf"
fi

if iptables -C DOCKER-USER -d 169.254.169.254/32 -j DROP 2>/dev/null; then
  pass "iptables DOCKER-USER blocks IPv4 IMDSv2 (169.254.169.254/32)"
else
  fail "Missing DOCKER-USER DROP rule for 169.254.169.254/32"
fi

if [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo no)" == "yes" ]]; then
  pass "System clock NTP synchronized"
else
  warn "NTP clock synchronization is not confirmed"
fi

echo "--- Disk space ---"
df -h / "$DATA_MOUNT"

# 5. Optional live container network verification (IMDS negative + DNS)
if [[ "$TEST_CONTAINER_NET" == true ]]; then
  echo "--- Container network check ---"
  if ! docker image inspect busybox:1.36 >/dev/null 2>&1; then
    echo "Pulling busybox:1.36 for network probe..."
    docker pull --quiet busybox:1.36 >/dev/null
  fi

  if timeout 4 docker run --rm busybox:1.36 wget -qO- -T 2 http://169.254.169.254/latest/meta-data/ >/dev/null 2>&1; then
    fail "Container reached 169.254.169.254 IMDS!"
  else
    pass "Container blocked from 169.254.169.254 IMDS"
  fi

  if timeout 6 docker run --rm busybox:1.36 nslookup ghcr.io >/dev/null 2>&1; then
    pass "Container DNS lookup for ghcr.io succeeded"
  else
    CONTAINER_RESOLV="$(docker run --rm busybox:1.36 cat /etc/resolv.conf 2>/dev/null | tr '\n' ' ' || true)"
    fail "Container DNS lookup for ghcr.io failed (container resolv.conf: $CONTAINER_RESOLV)"
  fi
fi

# 6. Optional Compose manifest validation
if [[ -n "${RELEASE_DIR:-}" ]]; then
  if docker compose --project-name shield-demo \
    --env-file "$RELEASE_DIR/release.env" \
    --file "$RELEASE_DIR/compose.demo.yml" config --quiet; then
    pass "docker compose config --quiet passed for $RELEASE_DIR"
  else
    fail "docker compose config validation failed for $RELEASE_DIR"
  fi
fi

echo "=== Summary: $FAILURES failure(s) ==="
if (( FAILURES > 0 )); then
  exit 1
fi

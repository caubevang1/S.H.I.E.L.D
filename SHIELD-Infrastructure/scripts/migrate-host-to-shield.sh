#!/usr/bin/env bash
# One-time EC2 host migration for the TrustPay -> S.H.I.E.L.D rename (02/12/2026).
# Run as root via AWS SSM, BEFORE the first `ec2-rollout.sh` with shield-* images.
#
#   migrate-host-to-shield.sh            # dry-run: print every action, change nothing
#   migrate-host-to-shield.sh --apply    # execute
#
# Steps (stops at the first failure):
#   1. Preconditions: old paths exist, new paths do not, data mount UUID recorded,
#      password_encryption = scram-sha-256 (SCRAM verifiers survive ALTER ROLE ... RENAME).
#   2. Stop writers of the old Compose stack (project trustpay-demo) and take a verified pg_dump.
#   3. PostgreSQL: create superuser shield_bootstrap (same password secret), rename
#      trustpay_migrator/trustpay_runtime -> shield_*, rename database trustpay_demo -> shield_demo.
#      Grants follow the role OID, so no re-grant is needed.
#   4. Stop the old stack, rewrite DSN secrets, move /etc/trustpay -> /etc/shield.
#   5. Move /opt/trustpay -> /opt/shield, convert TRUSTPAY_* keys in every release.env, git pull.
#   6. Remount the EBS data volume /srv/trustpay/data -> /srv/shield/data (fstab + docker drop-in),
#      verifying the same filesystem UUID.
# The old superuser trustpay_bootstrap is kept; drop it only after the first green rollout.
set -euo pipefail

APPLY=false
[[ "${1:-}" == "--apply" ]] && APPLY=true

OLD_ETC=/etc/trustpay
NEW_ETC=/etc/shield
OLD_OPT=/opt/trustpay
NEW_OPT=/opt/shield
OLD_DATA=/srv/trustpay/data
NEW_DATA=/srv/shield/data
OLD_DROPIN=/etc/systemd/system/docker.service.d/10-trustpay-data.conf
NEW_DROPIN=/etc/systemd/system/docker.service.d/10-shield-data.conf
LOCK_DIR=/tmp/shield-host-migration.lock
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

run() {
  echo "+ $*"
  if [[ "${APPLY}" == "true" ]]; then "$@"; fi
}
fail() { echo "[FAIL] $*" >&2; exit 1; }
pass() { echo "[OK] $*"; }

[[ "$(id -u)" == "0" ]] || fail "Run as root (sudo -i) via SSM."
mkdir "${LOCK_DIR}" 2>/dev/null || fail "Another migration is running (${LOCK_DIR})."
trap 'rmdir "${LOCK_DIR}" 2>/dev/null || true' EXIT

echo "=== Mode: $([[ ${APPLY} == true ]] && echo APPLY || echo DRY-RUN) ==="

echo "=== [1/6] Preconditions ==="
for p in "${OLD_ETC}/secrets" "${OLD_OPT}" "${OLD_DATA}"; do
  [[ -e "$p" ]] || fail "Missing ${p}"
done
for p in "${NEW_ETC}" "${NEW_OPT}"; do
  [[ ! -e "$p" ]] || fail "${p} already exists; aborting to avoid merging trees."
done
mountpoint -q "${OLD_DATA}" || fail "${OLD_DATA} is not a mountpoint."
DATA_UUID="$(findmnt -no UUID "${OLD_DATA}")"
[[ -n "${DATA_UUID}" ]] || fail "Cannot read UUID of ${OLD_DATA}."
grep -q "${OLD_DATA}" /etc/fstab || fail "${OLD_DATA} not declared in /etc/fstab."
pass "data volume UUID=${DATA_UUID}"

LATEST_RELEASE="$(find "${OLD_OPT}/releases" -mindepth 2 -maxdepth 2 -name release.env -printf '%T@ %h\n' \
  | sort -n | tail -1 | cut -d' ' -f2-)"
[[ -n "${LATEST_RELEASE}" ]] || fail "No release under ${OLD_OPT}/releases."
OLD_COMPOSE=(docker compose --project-name trustpay-demo --env-file "${LATEST_RELEASE}/release.env"
             --file "${LATEST_RELEASE}/compose.demo.yml")
pass "current release: ${LATEST_RELEASE}"

PG_CONTAINER="$("${OLD_COMPOSE[@]}" ps -q postgres || true)"
[[ -n "${PG_CONTAINER}" ]] || fail "postgres container of trustpay-demo is not running."

# psql_as <user> <db> [psql args...] <<<SQL — the password is read inside the container from
# the Docker secret, never placed in argv, env of the host CLI, or logs.
psql_as() {
  local user="$1" db="$2"
  shift 2
  docker exec -i "${PG_CONTAINER}" sh -c \
    'PGPASSWORD="$(cat /run/secrets/postgres_bootstrap_password)" exec psql -v ON_ERROR_STOP=1 -X -q "$@"' \
    sh -U "${user}" -d "${db}" "$@"
}

ENC="$(echo "SHOW password_encryption;" | psql_as trustpay_bootstrap postgres -At)"
[[ "${ENC}" == "scram-sha-256" ]] || fail "password_encryption=${ENC}; renaming would clear MD5 passwords."
pass "password_encryption=scram-sha-256"
CLASH="$(printf '%s\n' \
  "SELECT (SELECT count(*) FROM pg_roles WHERE rolname IN ('shield_migrator', 'shield_runtime'))" \
  "     + (SELECT count(*) FROM pg_database WHERE datname = 'shield_demo');" \
  | psql_as trustpay_bootstrap postgres -At)"
[[ "${CLASH}" == "0" ]] || fail "shield_migrator/shield_runtime/shield_demo already exist; refusing to rename."
pass "no shield_* role/database clash"

echo "=== [2/6] Stop writers & verified backup ==="
run "${OLD_COMPOSE[@]}" stop caddy frontend backend
BACKUP="${OLD_DATA}/backups-tmp/pre-shield-rename-${STAMP}.dump"
if [[ "${APPLY}" == "true" ]]; then
  mkdir -p "${OLD_DATA}/backups-tmp"
  docker exec "${PG_CONTAINER}" sh -c \
    'PGPASSWORD="$(cat /run/secrets/postgres_bootstrap_password)" pg_dump -Fc -U trustpay_bootstrap -d trustpay_demo' \
    > "${BACKUP}"
  [[ -s "${BACKUP}" ]] || fail "Backup is empty."
  docker exec -i "${PG_CONTAINER}" pg_restore --list < "${BACKUP}" > /dev/null || fail "Backup unreadable."
  sha256sum "${BACKUP}" | tee "${BACKUP}.sha256"
  if [[ -n "${BACKUP_BUCKET_URI:-}" ]]; then
    aws s3 cp "${BACKUP}" "${BACKUP_BUCKET_URI%/}/pre-migration/pre-shield-rename-${STAMP}.dump" \
      --sse AES256 --only-show-errors
  fi
else
  echo "+ pg_dump trustpay_demo -> ${BACKUP} (+ pg_restore --list, sha256, optional S3)"
fi

echo "=== [3/6] PostgreSQL roles & database ==="
# psql does not interpolate :'pw' inside dollar-quoted blocks, so build the statement with \gexec.
read -r -d '' SQL_BOOT <<'SQL' || true
SELECT format('CREATE ROLE shield_bootstrap WITH SUPERUSER LOGIN PASSWORD %L', :'pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_bootstrap') \gexec
SQL
read -r -d '' SQL_RENAME <<'SQL' || true
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
 WHERE datname = 'trustpay_demo' AND pid <> pg_backend_pid();
ALTER ROLE trustpay_migrator RENAME TO shield_migrator;
ALTER ROLE trustpay_runtime RENAME TO shield_runtime;
ALTER DATABASE trustpay_demo RENAME TO shield_demo;
SQL
if [[ "${APPLY}" == "true" ]]; then
  PW="$(docker exec "${PG_CONTAINER}" cat /run/secrets/postgres_bootstrap_password)"
  # printf is a bash builtin: the password never appears in a process argument list.
  printf '\\set pw %s\n%s\n' "'${PW//\'/\'\'}'" "${SQL_BOOT}" | psql_as trustpay_bootstrap postgres > /dev/null
  unset PW
  echo "${SQL_RENAME}" | psql_as shield_bootstrap postgres > /dev/null
  printf '%s\n' \
    "SELECT string_agg(rolname, ',' ORDER BY rolname) FROM pg_roles WHERE rolname LIKE 'shield\_%';" \
    "SELECT count(*) FROM pg_database WHERE datname = 'shield_demo';" \
    | psql_as shield_bootstrap postgres -At
else
  echo "+ CREATE ROLE shield_bootstrap SUPERUSER (password = existing postgres_bootstrap_password secret)"
  sed 's/^/+ /' <<< "${SQL_RENAME}"
fi

echo "=== [4/6] Stop old stack & move secrets ==="
run "${OLD_COMPOSE[@]}" down   # before moving /etc/trustpay: the old compose file references it
for f in migration_db_dsn runtime_db_dsn; do
  run sed -i -E 's/trustpay_(migrator|runtime|demo)/shield_\1/g' "${OLD_ETC}/secrets/${f}"
done
run mv "${OLD_ETC}" "${NEW_ETC}"

echo "=== [5/6] /opt tree & release.env keys ==="
run mv "${OLD_OPT}" "${NEW_OPT}"
if [[ "${APPLY}" == "true" ]]; then
  while IFS= read -r envf; do
    cp "${envf}" "${envf}.bak-${STAMP}"
    sed -i -E 's/^TRUSTPAY_/SHIELD_/' "${envf}"
  done < <(find "${NEW_OPT}/releases" -mindepth 2 -maxdepth 2 -name release.env)
  if git -C "${NEW_OPT}/src" rev-parse --git-dir > /dev/null 2>&1; then
    git -C "${NEW_OPT}/src" fetch --prune origin
    git -C "${NEW_OPT}/src" pull --ff-only
  fi
else
  echo "+ sed TRUSTPAY_ -> SHIELD_ in ${NEW_OPT}/releases/*/release.env (backups kept)"
  echo "+ git -C ${NEW_OPT}/src pull --ff-only"
fi

echo "=== [6/6] Data volume mountpoint ==="
run systemctl stop docker.socket docker.service
run umount "${OLD_DATA}"
run cp /etc/fstab "/etc/fstab.bak-${STAMP}"
run sed -i "s#${OLD_DATA}#${NEW_DATA}#" /etc/fstab
if [[ -f "${OLD_DROPIN}" ]]; then
  run cp "${OLD_DROPIN}" "${OLD_DROPIN}.bak-${STAMP}"
  run sed -i "s#${OLD_DATA}#${NEW_DATA}#g" "${OLD_DROPIN}"
  run mv "${OLD_DROPIN}" "${NEW_DROPIN}"
fi
run mkdir -p "${NEW_DATA}"
run systemctl daemon-reload
run findmnt --verify --tab-file /etc/fstab
run mount "${NEW_DATA}"
if [[ "${APPLY}" == "true" ]]; then
  [[ "$(findmnt -no UUID "${NEW_DATA}")" == "${DATA_UUID}" ]] || fail "UUID mismatch after remount."
  pass "data volume remounted at ${NEW_DATA} (UUID ${DATA_UUID})"
  rmdir "${OLD_DATA}" 2>/dev/null || true
  rmdir /srv/trustpay 2>/dev/null || true
fi
run systemctl start docker.service

cat <<EOF
=== Host migration $([[ ${APPLY} == true ]] && echo DONE || echo DRY-RUN COMPLETE) ===
Next: /opt/shield/scripts/ec2-rollout.sh <release_id> ghcr.io/<owner>/shield-backend@sha256:... \\
      ghcr.io/<owner>/shield-frontend@sha256:... --live --from $(basename "${LATEST_RELEASE}")
Rollback before the new rollout: restore /etc/fstab.bak-${STAMP} and the drop-in .bak, move the trees
back, ALTER ROLE/DATABASE ... RENAME back, then start the old release (ROLLOUT-TIERED-AUTONOMY.md §6).
EOF

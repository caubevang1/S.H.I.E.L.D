#!/bin/sh
set -eu

db() {
    PGPASSWORD=$(cat /run/secrets/runtime_password) \
    PGCONNECT_TIMEOUT=3 PGOPTIONS="-c statement_timeout=5000" \
        psql -X -qAt --no-password -v ON_ERROR_STOP=1 \
        -h db -U arena_runner -d trustpay_arena_m007 "$@"
}

case "$#:${1:-}:${2:-}" in
    1:checkpoint:)
        exec sleep infinity
        ;;
    1:check:)
        db <<'SQL'
SELECT jsonb_build_object(
    'marker', marker, 'revision', revision, 'config', config_sha,
    'instance', instance_id, 'db', current_database(), 'role', current_user,
    'version', current_setting('server_version'),
    'checkpointReadable', has_table_privilege(current_user, 'arena.checkpoint', 'SELECT'),
    'ledgerReadable', has_table_privilege(current_user, 'arena.ledger', 'SELECT'),
    'policyExecutable', has_function_privilege(current_user, 'arena.replay_one()', 'EXECUTE'),
    'seedExecutable', has_function_privilege(current_user, 'arena.seed_one()', 'EXECUTE'),
    'unarmed', NOT replay_armed,
    'noAdmin', NOT (rolsuper OR rolinherit OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls),
    'noMembership', NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = pg_roles.oid),
    'noCreate', NOT (has_database_privilege(current_user, current_database(), 'CREATE,TEMP')
                    OR has_schema_privilege(current_user, 'arena', 'CREATE')),
    'noTableWrites', NOT EXISTS (
        SELECT 1 FROM pg_class JOIN pg_namespace ON pg_class.relnamespace = pg_namespace.oid
         WHERE nspname = 'arena' AND relkind = 'r'
           AND (has_table_privilege(current_user, pg_class.oid, 'TRUNCATE,DELETE,TRIGGER')
                OR has_any_column_privilege(current_user, pg_class.oid, 'INSERT,UPDATE'))
    ),
    'bootstrapSeparate', NOT has_database_privilege(current_user, 'postgres', 'CONNECT'),
    'ipv4', family(inet_server_addr()) = 4,
    'wallets', (SELECT count(*) FROM arena.wallets),
    'entries', (SELECT count(*) FROM arena.ledger),
    'runs', (SELECT count(*) FROM arena.run_log)
)
FROM arena.checkpoint JOIN pg_roles ON rolname = current_user;
SQL
        ;;
    2:replay:M0-ARENA-REPLAY-01)
        db <<'SQL'
-- The snapshots are read from committed DB state, independently of the policy return value.
\o /dev/null
SELECT arena.seed_one();
\o
SELECT 'before=' || arena.observed_state()::text;
SELECT 'decision=' || arena.replay_one()::text;
SELECT 'after=' || arena.observed_state()::text;
SQL
        ;;
    *)
        printf '%s\n' 'Unsupported Arena action or case ID' >&2
        exit 64
        ;;
esac

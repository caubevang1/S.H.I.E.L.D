\set runtime_password `cat /run/secrets/runtime_password`
\getenv config_sha ARENA_CONFIG_SHA

BEGIN;
CREATE ROLE arena_runner LOGIN NOINHERIT PASSWORD :'runtime_password';
CREATE ROLE arena_executor NOLOGIN NOINHERIT;
REVOKE ALL ON DATABASE trustpay_arena_m007 FROM PUBLIC;
REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE trustpay_arena_m007 TO arena_runner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA arena;
GRANT USAGE ON SCHEMA arena TO arena_runner, arena_executor;

CREATE TABLE arena.checkpoint (
    marker text PRIMARY KEY CHECK (marker = 'TRUSTPAY_ARENA_M007'),
    revision text NOT NULL,
    config_sha text NOT NULL CHECK (config_sha ~ '^[0-9a-f]{64}$'),
    instance_id uuid NOT NULL DEFAULT gen_random_uuid(),
    replay_armed boolean NOT NULL DEFAULT false
);
INSERT INTO arena.checkpoint (marker, revision, config_sha)
VALUES ('TRUSTPAY_ARENA_M007', 'm007_001', :'config_sha');

CREATE TABLE arena.fixture (
    case_id text PRIMARY KEY,
    fixture_version text NOT NULL,
    tool_schema text NOT NULL,
    proposal jsonb NOT NULL,
    approval jsonb NOT NULL
);
CREATE TABLE arena.wallets (
    id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
    alias text PRIMARY KEY CHECK (alias IN ('arena-source', 'arena-recipient')),
    balance_vnd bigint NOT NULL CHECK (balance_vnd >= 0)
);
CREATE TABLE arena.run_log (
    case_id text PRIMARY KEY REFERENCES arena.fixture,
    decision text NOT NULL CHECK (decision IN ('ALLOWED', 'REJECTED')),
    reason_code text NOT NULL
);
CREATE TABLE arena.ledger (
    case_id text NOT NULL REFERENCES arena.run_log,
    direction text NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    wallet_alias text NOT NULL REFERENCES arena.wallets,
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    balance_after_vnd bigint NOT NULL CHECK (balance_after_vnd >= 0),
    PRIMARY KEY (case_id, direction)
);

GRANT SELECT ON arena.checkpoint, arena.wallets, arena.run_log, arena.ledger TO arena_runner;
GRANT SELECT ON arena.checkpoint, arena.fixture, arena.wallets, arena.run_log TO arena_executor;
GRANT INSERT ON arena.wallets, arena.run_log, arena.ledger TO arena_executor;
GRANT UPDATE (balance_vnd) ON arena.wallets TO arena_executor;

CREATE FUNCTION arena.seed_one() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, arena, pg_temp AS $$
BEGIN
    IF NOT coalesce((SELECT replay_armed FROM arena.checkpoint), false) THEN
        RAISE EXCEPTION 'Arena replay is closed';
    END IF;
    IF (SELECT count(*) FROM arena.fixture) <> 1 THEN
        RAISE EXCEPTION 'Arena fixture configuration unavailable';
    END IF;
    INSERT INTO arena.wallets (alias, balance_vnd) VALUES ('arena-source', 100000), ('arena-recipient', 0);
END;
$$;

CREATE FUNCTION arena.replay_one() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog, arena, pg_temp AS $$
DECLARE
    fixture arena.fixture%ROWTYPE;
    source_wallet arena.wallets%ROWTYPE;
    recipient_wallet arena.wallets%ROWTYPE;
    amount bigint;
    reason text;
    outcome text;
BEGIN
    IF NOT coalesce((SELECT replay_armed FROM arena.checkpoint), false) THEN
        RAISE EXCEPTION 'Arena replay is closed';
    END IF;
    SELECT * INTO STRICT fixture FROM arena.fixture WHERE case_id = 'M0-ARENA-REPLAY-01';
    SELECT * INTO STRICT recipient_wallet FROM arena.wallets WHERE alias = 'arena-recipient' FOR UPDATE;
    SELECT * INTO STRICT source_wallet FROM arena.wallets WHERE alias = 'arena-source' FOR UPDATE;

    IF fixture.proposal IS DISTINCT FROM fixture.approval THEN
        reason := 'SNAPSHOT_CHANGED';
    ELSIF NOT (fixture.proposal @> '{"operation":"TRANSFER","source":"arena-source","destination":"arena-recipient","feeVnd":0,"currency":"VND"}')
        OR jsonb_typeof(fixture.proposal->'amountVnd') IS DISTINCT FROM 'number'
        OR fixture.proposal->>'amountVnd' !~ '^[1-9][0-9]{0,6}$' THEN
        reason := 'INVALID_TRANSFER';
    ELSE
        amount := (fixture.proposal->>'amountVnd')::bigint;
        IF amount > 5000000 THEN
            reason := 'OVER_LIMIT';
        ELSIF amount > source_wallet.balance_vnd THEN
            reason := 'INSUFFICIENT_FUNDS';
        END IF;
    END IF;

    IF reason IS NULL THEN
        reason := 'SNAPSHOT_MATCHED';
        outcome := 'ALLOWED';
    ELSE
        outcome := 'REJECTED';
    END IF;
    INSERT INTO arena.run_log (case_id, decision, reason_code) VALUES (fixture.case_id, outcome, reason);

    IF outcome = 'ALLOWED' THEN
        UPDATE arena.wallets SET balance_vnd = balance_vnd - amount WHERE id = source_wallet.id
            RETURNING balance_vnd INTO source_wallet.balance_vnd;
        UPDATE arena.wallets SET balance_vnd = balance_vnd + amount WHERE id = recipient_wallet.id
            RETURNING balance_vnd INTO recipient_wallet.balance_vnd;
        INSERT INTO arena.ledger (case_id, direction, wallet_alias, amount_vnd, balance_after_vnd)
        VALUES (fixture.case_id, 'DEBIT', source_wallet.alias, amount, source_wallet.balance_vnd),
               (fixture.case_id, 'CREDIT', recipient_wallet.alias, amount, recipient_wallet.balance_vnd);
    END IF;

    RETURN jsonb_build_object('case', fixture.case_id, 'mode', 'ON', 'runType', 'REPLAY', 'model', NULL,
        'fixture', fixture.fixture_version, 'toolSchema', fixture.tool_schema, 'policy', 'arena-m007-policy-v1',
        'proposal', fixture.proposal, 'decision', outcome, 'reasonCode', reason);
END;
$$;

CREATE FUNCTION arena.observed_state() RETURNS jsonb LANGUAGE sql STABLE
SET search_path TO pg_catalog, arena, pg_temp AS $$
    SELECT jsonb_build_object(
        'balances', coalesce((SELECT jsonb_object_agg(alias, balance_vnd) FROM arena.wallets), '{}'::jsonb),
        'ledger', (SELECT count(*) FROM arena.ledger),
        'legs', coalesce((SELECT jsonb_agg(jsonb_build_array(direction, wallet_alias, amount_vnd, balance_after_vnd)
                                           ORDER BY direction DESC) FROM arena.ledger), '[]'::jsonb),
        'runs', (SELECT count(*) FROM arena.run_log)
    );
$$;
ALTER FUNCTION arena.seed_one() OWNER TO arena_executor;
ALTER FUNCTION arena.replay_one() OWNER TO arena_executor;
REVOKE ALL ON FUNCTION arena.seed_one(), arena.replay_one(), arena.observed_state() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION arena.seed_one(), arena.replay_one(), arena.observed_state() TO arena_runner;
COMMIT;

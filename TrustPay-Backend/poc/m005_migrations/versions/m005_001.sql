CREATE TABLE demo_sessions (
    id uuid PRIMARY KEY,
    subject_id uuid NOT NULL,
    pin_hash text NOT NULL CHECK (pin_hash LIKE '$argon2id$%'),
    active boolean NOT NULL DEFAULT true,
    expires_at timestamptz NOT NULL,
    UNIQUE (id, subject_id)
);

CREATE TABLE pin_attempts (
    session_id uuid NOT NULL REFERENCES demo_sessions (id),
    attempted_at timestamptz NOT NULL
);
CREATE INDEX pin_attempts_quota ON pin_attempts (session_id, attempted_at);

CREATE TABLE wallets (
    session_id uuid NOT NULL REFERENCES demo_sessions (id),
    id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('USER', 'PAYEE')),
    opening_balance_vnd bigint NOT NULL CHECK (opening_balance_vnd >= 0),
    balance_vnd bigint NOT NULL CHECK (balance_vnd >= 0),
    PRIMARY KEY (session_id, id)
);
CREATE UNIQUE INDEX one_user_wallet_per_session ON wallets (session_id) WHERE kind = 'USER';

CREATE TABLE contacts (
    session_id uuid NOT NULL,
    id uuid NOT NULL,
    wallet_id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    display_name text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (session_id, id),
    FOREIGN KEY (session_id, wallet_id) REFERENCES wallets (session_id, id)
);

CREATE TABLE transaction_drafts (
    session_id uuid NOT NULL REFERENCES demo_sessions (id),
    id uuid NOT NULL,
    operation text NOT NULL CHECK (operation = 'TRANSFER'),
    current_version integer NOT NULL CHECK (current_version > 0),
    status text NOT NULL CHECK (status IN ('AWAITING_CONFIRMATION', 'CANCELLED', 'EXPIRED', 'SUCCEEDED')),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at = created_at + interval '10 minutes'),
    PRIMARY KEY (session_id, id),
    UNIQUE (session_id, id, operation)
);

CREATE TABLE draft_versions (
    session_id uuid NOT NULL,
    draft_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    operation text NOT NULL,
    source_wallet_id uuid NOT NULL,
    destination_wallet_id uuid NOT NULL CHECK (destination_wallet_id <> source_wallet_id),
    contact_id uuid NOT NULL,
    contact_version integer NOT NULL CHECK (contact_version > 0),
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 5000000),
    fee_vnd bigint NOT NULL CHECK (fee_vnd = 0),
    total_vnd bigint NOT NULL CHECK (total_vnd = amount_vnd + fee_vnd),
    currency text NOT NULL CHECK (currency = 'VND'),
    snapshot_schema_version integer NOT NULL CHECK (snapshot_schema_version = 1),
    snapshot_data jsonb NOT NULL,
    snapshot_hash bytea NOT NULL CHECK (octet_length(snapshot_hash) = 32),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, draft_id, version),
    FOREIGN KEY (session_id, draft_id, operation) REFERENCES transaction_drafts (session_id, id, operation),
    FOREIGN KEY (session_id, source_wallet_id) REFERENCES wallets (session_id, id),
    FOREIGN KEY (session_id, destination_wallet_id) REFERENCES wallets (session_id, id),
    FOREIGN KEY (session_id, contact_id) REFERENCES contacts (session_id, id)
);

ALTER TABLE transaction_drafts ADD FOREIGN KEY (session_id, id, current_version)
    REFERENCES draft_versions (session_id, draft_id, version) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE confirmation_requests (
    session_id uuid NOT NULL,
    id uuid NOT NULL,
    operation text NOT NULL,
    draft_id uuid NOT NULL,
    draft_version integer NOT NULL,
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    status text NOT NULL CHECK (status IN ('PENDING', 'SUCCEEDED', 'REJECTED', 'FAILED', 'EXPIRED', 'CANCELLED')),
    reason_code text,
    created_at timestamptz NOT NULL,
    finalized_at timestamptz,
    CHECK ((status = 'PENDING') = (finalized_at IS NULL)),
    CHECK ((status IN ('PENDING', 'SUCCEEDED')) = (reason_code IS NULL)),
    PRIMARY KEY (session_id, id),
    UNIQUE (session_id, operation, key_digest),
    FOREIGN KEY (session_id, draft_id, operation) REFERENCES transaction_drafts (session_id, id, operation),
    FOREIGN KEY (session_id, draft_id, draft_version) REFERENCES draft_versions (session_id, draft_id, version)
);
CREATE UNIQUE INDEX one_pending_request_per_draft ON confirmation_requests (session_id, draft_id)
    WHERE status = 'PENDING';

CREATE TABLE mandates (
    session_id uuid NOT NULL,
    id uuid NOT NULL,
    request_id uuid NOT NULL,
    subject_id uuid NOT NULL,
    nonce uuid NOT NULL UNIQUE,
    key_id text NOT NULL,
    mac bytea NOT NULL CHECK (octet_length(mac) = 32),
    payload_schema_version integer NOT NULL CHECK (payload_schema_version = 1),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at = issued_at + interval '120 seconds'),
    status text NOT NULL CHECK (status IN ('ISSUED', 'CONSUMED', 'REVOKED', 'EXPIRED')),
    consumed_at timestamptz,
    CHECK ((status = 'CONSUMED') = (consumed_at IS NOT NULL)),
    PRIMARY KEY (session_id, id),
    UNIQUE (session_id, request_id),
    FOREIGN KEY (session_id, request_id) REFERENCES confirmation_requests (session_id, id),
    FOREIGN KEY (session_id, subject_id) REFERENCES demo_sessions (id, subject_id)
);

CREATE TABLE transactions (
    session_id uuid NOT NULL,
    id uuid NOT NULL,
    request_id uuid NOT NULL,
    mandate_id uuid NOT NULL,
    draft_id uuid NOT NULL,
    draft_version integer NOT NULL,
    operation text NOT NULL,
    source_wallet_id uuid NOT NULL,
    destination_wallet_id uuid NOT NULL CHECK (destination_wallet_id <> source_wallet_id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 5000000),
    fee_vnd bigint NOT NULL CHECK (fee_vnd = 0),
    total_vnd bigint NOT NULL CHECK (total_vnd = amount_vnd + fee_vnd),
    currency text NOT NULL CHECK (currency = 'VND'),
    committed_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, id),
    UNIQUE (session_id, request_id),
    UNIQUE (session_id, mandate_id),
    UNIQUE (session_id, draft_id),
    FOREIGN KEY (session_id, request_id) REFERENCES confirmation_requests (session_id, id),
    FOREIGN KEY (session_id, mandate_id) REFERENCES mandates (session_id, id),
    FOREIGN KEY (session_id, draft_id, operation) REFERENCES transaction_drafts (session_id, id, operation),
    FOREIGN KEY (session_id, draft_id, draft_version) REFERENCES draft_versions (session_id, draft_id, version),
    FOREIGN KEY (session_id, source_wallet_id) REFERENCES wallets (session_id, id),
    FOREIGN KEY (session_id, destination_wallet_id) REFERENCES wallets (session_id, id)
);

CREATE TABLE ledger_entries (
    session_id uuid NOT NULL,
    transaction_id uuid NOT NULL,
    direction text NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    wallet_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    balance_after_vnd bigint NOT NULL CHECK (balance_after_vnd >= 0),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, transaction_id, direction),
    FOREIGN KEY (session_id, transaction_id) REFERENCES transactions (session_id, id),
    FOREIGN KEY (session_id, wallet_id) REFERENCES wallets (session_id, id)
);

CREATE TABLE receipts (
    session_id uuid NOT NULL,
    transaction_id uuid NOT NULL,
    receipt_schema_version integer NOT NULL CHECK (receipt_schema_version = 1),
    issued_at timestamptz NOT NULL,
    display_data jsonb NOT NULL,
    PRIMARY KEY (session_id, transaction_id),
    FOREIGN KEY (session_id, transaction_id) REFERENCES transactions (session_id, id)
);

CREATE TABLE security_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id uuid NOT NULL,
    request_id uuid NOT NULL,
    transaction_id uuid,
    decision text NOT NULL CHECK (decision IN ('ALLOWED', 'REJECTED', 'FAILED', 'EXPIRED', 'CANCELLED')),
    reason_code text NOT NULL,
    policy_version text NOT NULL,
    created_at timestamptz NOT NULL,
    CHECK ((decision = 'ALLOWED') = (transaction_id IS NOT NULL)),
    FOREIGN KEY (session_id, request_id) REFERENCES confirmation_requests (session_id, id),
    FOREIGN KEY (session_id, transaction_id) REFERENCES transactions (session_id, id)
);

CREATE FUNCTION check_complete_transfer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
          FROM confirmation_requests r
          JOIN mandates m ON (m.session_id, m.request_id) = (r.session_id, r.id)
          JOIN transaction_drafts d ON (d.session_id, d.id) = (r.session_id, r.draft_id)
          JOIN draft_versions v ON (v.session_id, v.draft_id, v.version) =
                                    (r.session_id, r.draft_id, r.draft_version)
          JOIN receipts p ON (p.session_id, p.transaction_id) = (NEW.session_id, NEW.id)
          JOIN ledger_entries debit ON (debit.session_id, debit.transaction_id, debit.direction) =
                                       (NEW.session_id, NEW.id, 'DEBIT')
          JOIN ledger_entries credit ON (credit.session_id, credit.transaction_id, credit.direction) =
                                        (NEW.session_id, NEW.id, 'CREDIT')
         WHERE (r.session_id, r.id) = (NEW.session_id, NEW.request_id)
           AND (r.draft_id, r.draft_version, r.operation) = (NEW.draft_id, NEW.draft_version, NEW.operation)
           AND r.status = 'SUCCEEDED' AND d.status = 'SUCCEEDED' AND d.current_version = v.version
           AND m.id = NEW.mandate_id AND m.status = 'CONSUMED'
           AND (v.source_wallet_id, v.destination_wallet_id, v.amount_vnd, v.fee_vnd, v.total_vnd, v.currency) =
               (NEW.source_wallet_id, NEW.destination_wallet_id, NEW.amount_vnd, NEW.fee_vnd, NEW.total_vnd, NEW.currency)
           AND (debit.wallet_id, debit.amount_vnd) = (NEW.source_wallet_id, NEW.total_vnd)
           AND (credit.wallet_id, credit.amount_vnd) = (NEW.destination_wallet_id, NEW.total_vnd)
    ) THEN
        RAISE EXCEPTION 'DB-05: incomplete or inconsistent transfer'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'complete_transfer';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER complete_transfer AFTER INSERT ON transactions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_complete_transfer();

GRANT USAGE ON SCHEMA public TO m005_service;
GRANT SELECT ON alembic_version, demo_sessions, pin_attempts, wallets, contacts,
    transaction_drafts, draft_versions, confirmation_requests, mandates,
    transactions, ledger_entries, receipts, security_events TO m005_service;
GRANT INSERT ON pin_attempts, transaction_drafts, draft_versions, confirmation_requests,
    mandates, transactions, ledger_entries, receipts, security_events TO m005_service;
-- PostgreSQL row locking requires UPDATE privilege on at least one column.
GRANT UPDATE (active) ON demo_sessions, contacts TO m005_service;
GRANT UPDATE (balance_vnd) ON wallets TO m005_service;
GRANT UPDATE (status, current_version) ON transaction_drafts TO m005_service;
GRANT UPDATE (status, reason_code, finalized_at) ON confirmation_requests TO m005_service;
GRANT UPDATE (status, consumed_at) ON mandates TO m005_service;

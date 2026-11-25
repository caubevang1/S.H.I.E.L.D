"""M2 protected transfer: drafts, versions, confirmations, mandates, transactions, ledger, receipts.

Revision ID: 0002_m2_protected_transfer
Revises: 0001_m1_foundations
Create Date: 2026-11-26 08:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_m2_protected_transfer"
down_revision: str | Sequence[str] | None = "0001_m1_foundations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE transaction_drafts (
            session_id uuid NOT NULL REFERENCES demo_sessions (id),
            id uuid NOT NULL,
            operation text NOT NULL CHECK (operation IN ('TRANSFER', 'PAY_BILL', 'CINEMA_CHECKOUT')),
            current_version integer NOT NULL CHECK (current_version > 0),
            status text NOT NULL CHECK (
                status IN ('AWAITING_CONFIRMATION', 'CANCELLED', 'EXPIRED', 'SUCCEEDED')
            ),
            correlation_id uuid NOT NULL,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (expires_at = created_at + interval '10 minutes'),
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, id, operation)
        );

        CREATE TABLE draft_versions (
            session_id uuid NOT NULL,
            draft_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            operation text NOT NULL CHECK (operation IN ('TRANSFER', 'PAY_BILL', 'CINEMA_CHECKOUT')),
            source_wallet_id uuid NOT NULL,
            destination_wallet_id uuid NOT NULL CHECK (destination_wallet_id <> source_wallet_id),
            contact_id uuid,
            contact_version integer,
            bill_id uuid,
            cart_id uuid,
            merchant_id uuid,
            amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 5000000),
            fee_vnd bigint NOT NULL CHECK (fee_vnd = 0),
            total_vnd bigint NOT NULL CHECK (total_vnd = amount_vnd + fee_vnd),
            currency text NOT NULL CHECK (currency = 'VND'),
            note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 140),
            snapshot_schema_version integer NOT NULL CHECK (snapshot_schema_version = 1),
            snapshot_data jsonb NOT NULL,
            snapshot_hash bytea NOT NULL CHECK (octet_length(snapshot_hash) = 32),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (session_id, draft_id, version),
            CONSTRAINT ck_draft_versions_operation_fks CHECK (
                (
                    operation = 'TRANSFER'
                    AND contact_id IS NOT NULL
                    AND contact_version IS NOT NULL
                    AND contact_version > 0
                    AND bill_id IS NULL
                    AND cart_id IS NULL
                    AND merchant_id IS NULL
                ) OR (
                    operation = 'PAY_BILL'
                    AND bill_id IS NOT NULL
                    AND merchant_id IS NOT NULL
                    AND contact_id IS NULL
                    AND contact_version IS NULL
                    AND cart_id IS NULL
                ) OR (
                    operation = 'CINEMA_CHECKOUT'
                    AND cart_id IS NOT NULL
                    AND merchant_id IS NOT NULL
                    AND contact_id IS NULL
                    AND contact_version IS NULL
                    AND bill_id IS NULL
                )
            ),
            FOREIGN KEY (session_id, draft_id, operation)
                REFERENCES transaction_drafts (session_id, id, operation),
            FOREIGN KEY (session_id, source_wallet_id) REFERENCES wallets (session_id, id),
            FOREIGN KEY (session_id, destination_wallet_id) REFERENCES wallets (session_id, id),
            FOREIGN KEY (session_id, contact_id) REFERENCES contacts (session_id, id),
            FOREIGN KEY (session_id, bill_id) REFERENCES bills (session_id, id),
            FOREIGN KEY (session_id, cart_id) REFERENCES carts (session_id, id),
            FOREIGN KEY (session_id, merchant_id) REFERENCES merchants (session_id, id)
        );

        ALTER TABLE transaction_drafts
            ADD CONSTRAINT fk_drafts_current_version
            FOREIGN KEY (session_id, id, current_version)
            REFERENCES draft_versions (session_id, draft_id, version)
            DEFERRABLE INITIALLY DEFERRED;

        CREATE TABLE confirmation_requests (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            operation text NOT NULL CHECK (operation IN ('TRANSFER', 'PAY_BILL', 'CINEMA_CHECKOUT')),
            draft_id uuid NOT NULL,
            draft_version integer NOT NULL,
            key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
            fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
            status text NOT NULL CHECK (
                status IN ('PENDING', 'SUCCEEDED', 'REJECTED', 'FAILED', 'EXPIRED', 'CANCELLED')
            ),
            reason_code text,
            created_at timestamptz NOT NULL,
            finalized_at timestamptz,
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, operation, key_digest),
            CONSTRAINT ck_confirmation_finalized_at CHECK ((status = 'PENDING') = (finalized_at IS NULL)),
            CONSTRAINT ck_confirmation_reason_code CHECK (
                (status IN ('PENDING', 'SUCCEEDED')) = (reason_code IS NULL)
            ),
            FOREIGN KEY (session_id, draft_id, operation)
                REFERENCES transaction_drafts (session_id, id, operation),
            FOREIGN KEY (session_id, draft_id, draft_version)
                REFERENCES draft_versions (session_id, draft_id, version)
        );
        CREATE UNIQUE INDEX uq_one_pending_request_per_draft
            ON confirmation_requests (session_id, draft_id)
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
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, request_id),
            CONSTRAINT ck_mandate_consumed_at CHECK ((status = 'CONSUMED') = (consumed_at IS NOT NULL)),
            FOREIGN KEY (session_id, request_id) REFERENCES confirmation_requests (session_id, id),
            FOREIGN KEY (session_id, subject_id) REFERENCES demo_sessions (id, subject_id)
        );
        CREATE INDEX ix_mandates_status_expires ON mandates (status, expires_at);

        CREATE TABLE transactions (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            request_id uuid NOT NULL,
            mandate_id uuid NOT NULL,
            draft_id uuid NOT NULL,
            draft_version integer NOT NULL,
            correlation_id uuid NOT NULL,
            operation text NOT NULL CHECK (operation IN ('TRANSFER', 'PAY_BILL', 'CINEMA_CHECKOUT')),
            bill_id uuid,
            cart_id uuid,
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
            FOREIGN KEY (session_id, draft_id, operation)
                REFERENCES transaction_drafts (session_id, id, operation),
            FOREIGN KEY (session_id, draft_id, draft_version)
                REFERENCES draft_versions (session_id, draft_id, version),
            FOREIGN KEY (session_id, source_wallet_id) REFERENCES wallets (session_id, id),
            FOREIGN KEY (session_id, destination_wallet_id) REFERENCES wallets (session_id, id),
            FOREIGN KEY (session_id, bill_id) REFERENCES bills (session_id, id),
            FOREIGN KEY (session_id, cart_id) REFERENCES carts (session_id, id)
        );
        CREATE UNIQUE INDEX uq_transactions_session_bill
            ON transactions (session_id, bill_id)
            WHERE bill_id IS NOT NULL;
        CREATE UNIQUE INDEX uq_transactions_session_cart
            ON transactions (session_id, cart_id)
            WHERE cart_id IS NOT NULL;
        CREATE INDEX ix_transactions_session_committed_desc
            ON transactions (session_id, committed_at DESC, id DESC);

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
        CREATE INDEX ix_ledger_entries_session_wallet_created
            ON ledger_entries (session_id, wallet_id, created_at, transaction_id);

        CREATE TABLE receipts (
            transaction_id uuid PRIMARY KEY,
            session_id uuid NOT NULL,
            receipt_schema_version integer NOT NULL CHECK (receipt_schema_version = 1),
            issued_at timestamptz NOT NULL,
            display_data jsonb NOT NULL,
            UNIQUE (session_id, transaction_id),
            FOREIGN KEY (session_id, transaction_id) REFERENCES transactions (session_id, id)
        );

        ALTER TABLE security_events
            ADD CONSTRAINT fk_security_events_transaction
            FOREIGN KEY (session_id, transaction_id)
            REFERENCES transactions (session_id, id);

        CREATE FUNCTION check_complete_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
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
                   AND (r.draft_id, r.draft_version, r.operation) =
                       (NEW.draft_id, NEW.draft_version, NEW.operation)
                   AND r.status = 'SUCCEEDED'
                   AND d.status = 'SUCCEEDED'
                   AND d.current_version = v.version
                   AND d.correlation_id = NEW.correlation_id
                   AND m.id = NEW.mandate_id
                   AND m.status = 'CONSUMED'
                   AND (v.source_wallet_id, v.destination_wallet_id, v.amount_vnd, v.fee_vnd, v.total_vnd, v.currency) =
                       (NEW.source_wallet_id, NEW.destination_wallet_id, NEW.amount_vnd, NEW.fee_vnd, NEW.total_vnd, NEW.currency)
                   AND v.bill_id IS NOT DISTINCT FROM NEW.bill_id
                   AND v.cart_id IS NOT DISTINCT FROM NEW.cart_id
                   AND (debit.wallet_id, debit.amount_vnd) = (NEW.source_wallet_id, NEW.total_vnd)
                   AND (credit.wallet_id, credit.amount_vnd) = (NEW.destination_wallet_id, NEW.total_vnd)
            ) THEN
                RAISE EXCEPTION 'DB-05: incomplete or inconsistent transaction'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'complete_transaction';
            END IF;
            RETURN NULL;
        END;
        $$;

        CREATE CONSTRAINT TRIGGER complete_transaction
            AFTER INSERT ON transactions
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION check_complete_transaction();

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                GRANT SELECT ON
                    transaction_drafts,
                    draft_versions,
                    confirmation_requests,
                    mandates,
                    transactions,
                    ledger_entries,
                    receipts
                TO trustpay_runtime;

                GRANT INSERT ON
                    transaction_drafts,
                    draft_versions,
                    confirmation_requests,
                    mandates,
                    transactions,
                    ledger_entries,
                    receipts
                TO trustpay_runtime;

                GRANT UPDATE (status) ON contacts TO trustpay_runtime;
                GRANT UPDATE (current_version, status) ON transaction_drafts TO trustpay_runtime;
                GRANT UPDATE (status, reason_code, finalized_at) ON confirmation_requests TO trustpay_runtime;
                GRANT UPDATE (status, consumed_at) ON mandates TO trustpay_runtime;
                GRANT UPDATE (status, version, paid_at) ON bills TO trustpay_runtime;
                GRANT UPDATE (status, version, total_vnd, updated_at) ON carts TO trustpay_runtime;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER IF EXISTS complete_transaction ON transactions;
        DROP FUNCTION IF EXISTS check_complete_transaction();
        ALTER TABLE security_events DROP CONSTRAINT IF EXISTS fk_security_events_transaction;
        DROP TABLE IF EXISTS receipts;
        DROP TABLE IF EXISTS ledger_entries;
        DROP TABLE IF EXISTS transactions;
        DROP TABLE IF EXISTS mandates;
        DROP TABLE IF EXISTS confirmation_requests;
        ALTER TABLE transaction_drafts DROP CONSTRAINT IF EXISTS fk_drafts_current_version;
        DROP TABLE IF EXISTS draft_versions;
        DROP TABLE IF EXISTS transaction_drafts;
        """
    )

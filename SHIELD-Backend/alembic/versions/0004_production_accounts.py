"""Production user accounts, persistent auth sessions, top-ups, and atomic P2P transfers.

Revision ID: 0004_production_accounts
Revises: 0003_m4_cart_items_grants
Create Date: 2026-11-25 21:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_production_accounts"
down_revision: str | Sequence[str] | None = "0003_m4_cart_items_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY,
            email text NOT NULL UNIQUE,
            display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 80),
            password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
            pin_hash text NOT NULL CHECK (pin_hash LIKE '$argon2id$%'),
            account_scope_id uuid NOT NULL UNIQUE REFERENCES demo_sessions (id),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED')),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );

        CREATE TABLE auth_sessions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users (id),
            token_digest bytea NOT NULL UNIQUE CHECK (octet_length(token_digest) = 32),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz
        );
        CREATE INDEX ix_auth_sessions_status_expires
            ON auth_sessions (status, expires_at);
        CREATE INDEX ix_auth_sessions_user_status
            ON auth_sessions (user_id, status);

        ALTER TABLE contacts
            ADD COLUMN linked_user_id uuid REFERENCES users (id);

        CREATE TABLE wallet_topups (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES demo_sessions (id),
            wallet_id uuid NOT NULL,
            amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 10000 AND 50000000),
            balance_after_vnd bigint NOT NULL CHECK (balance_after_vnd >= 0),
            note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 140),
            created_at timestamptz NOT NULL,
            FOREIGN KEY (session_id, wallet_id) REFERENCES wallets (session_id, id)
        );
        CREATE INDEX ix_wallet_topups_session_created_desc
            ON wallet_topups (session_id, created_at DESC, id DESC);

        CREATE TABLE p2p_incoming_transfers (
            id uuid PRIMARY KEY,
            recipient_session_id uuid NOT NULL REFERENCES demo_sessions (id),
            recipient_wallet_id uuid NOT NULL,
            sender_user_id uuid REFERENCES users (id),
            sender_display_name text NOT NULL,
            sender_email text NOT NULL,
            source_session_id uuid NOT NULL,
            source_transaction_id uuid NOT NULL,
            amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 5000000),
            note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 140),
            committed_at timestamptz NOT NULL,
            UNIQUE (source_session_id, source_transaction_id),
            FOREIGN KEY (recipient_session_id, recipient_wallet_id)
                REFERENCES wallets (session_id, id),
            FOREIGN KEY (source_session_id, source_transaction_id)
                REFERENCES transactions (session_id, id)
        );
        CREATE INDEX ix_p2p_incoming_recipient_committed_desc
            ON p2p_incoming_transfers (recipient_session_id, committed_at DESC, id DESC);

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                GRANT SELECT, INSERT ON
                    users,
                    auth_sessions,
                    wallet_topups,
                    p2p_incoming_transfers
                TO trustpay_runtime;

                GRANT UPDATE (display_name, password_hash, pin_hash, status, updated_at)
                    ON users TO trustpay_runtime;
                GRANT UPDATE (status, revoked_at)
                    ON auth_sessions TO trustpay_runtime;
                GRANT UPDATE (demo_pin_hash)
                    ON demo_sessions TO trustpay_runtime;
                GRANT UPDATE (version)
                    ON contacts TO trustpay_runtime;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                REVOKE UPDATE (version) ON contacts FROM trustpay_runtime;
                REVOKE UPDATE (demo_pin_hash) ON demo_sessions FROM trustpay_runtime;
            END IF;
        END
        $$;
        DROP TABLE IF EXISTS p2p_incoming_transfers;
        DROP TABLE IF EXISTS wallet_topups;
        ALTER TABLE contacts DROP COLUMN IF EXISTS linked_user_id;
        DROP TABLE IF EXISTS auth_sessions;
        DROP TABLE IF EXISTS users;
        """
    )

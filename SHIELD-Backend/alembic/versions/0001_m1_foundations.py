"""M1 foundations: roles, demo sessions, usage quotas, wallets, registry, conversations, audit.

Revision ID: 0001_m1_foundations
Revises:
Create Date: 2026-11-25 04:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_m1_foundations"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE demo_sessions (
            id uuid PRIMARY KEY,
            subject_id uuid NOT NULL,
            token_digest bytea NOT NULL CHECK (octet_length(token_digest) = 32),
            demo_pin_hash text NOT NULL CHECK (demo_pin_hash LIKE '$argon2id$%'),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            UNIQUE (token_digest),
            UNIQUE (id, subject_id)
        );
        CREATE INDEX ix_demo_sessions_status_expires
            ON demo_sessions (status, expires_at);

        CREATE TABLE session_usage (
            session_id uuid PRIMARY KEY REFERENCES demo_sessions (id),
            llm_turns integer NOT NULL DEFAULT 0 CHECK (llm_turns >= 0),
            stt_requests integer NOT NULL DEFAULT 0 CHECK (stt_requests >= 0),
            pin_attempt_count integer NOT NULL DEFAULT 0 CHECK (pin_attempt_count >= 0),
            pin_window_started_at timestamptz,
            updated_at timestamptz NOT NULL
        );

        CREATE TABLE wallets (
            session_id uuid NOT NULL REFERENCES demo_sessions (id),
            id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('USER', 'PAYEE', 'MERCHANT_SETTLEMENT')),
            opening_balance_vnd bigint NOT NULL CHECK (opening_balance_vnd >= 0),
            balance_vnd bigint NOT NULL CHECK (balance_vnd >= 0),
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'CLOSED')),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (session_id, id)
        );
        CREATE UNIQUE INDEX uq_one_user_wallet_per_session
            ON wallets (session_id) WHERE kind = 'USER';

        CREATE TABLE contacts (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            display_name text NOT NULL,
            normalized_name text NOT NULL,
            masked_account text NOT NULL,
            target_wallet_id uuid NOT NULL,
            status text NOT NULL CHECK (status IN ('ACTIVE', 'INACTIVE')),
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            PRIMARY KEY (session_id, id),
            FOREIGN KEY (session_id, target_wallet_id) REFERENCES wallets (session_id, id)
        );
        CREATE INDEX ix_contacts_session_norm_name
            ON contacts (session_id, normalized_name);

        CREATE TABLE merchants (
            session_id uuid NOT NULL REFERENCES demo_sessions (id),
            id uuid NOT NULL,
            fixture_code text NOT NULL,
            display_name text NOT NULL,
            category text NOT NULL CHECK (category IN ('UTILITY', 'CINEMA')),
            verified boolean NOT NULL,
            status text NOT NULL CHECK (status IN ('ACTIVE', 'INACTIVE')),
            settlement_wallet_id uuid NOT NULL,
            untrusted_promo_text text,
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, fixture_code),
            FOREIGN KEY (session_id, settlement_wallet_id) REFERENCES wallets (session_id, id)
        );

        CREATE TABLE catalog_items (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            merchant_id uuid NOT NULL,
            sku text NOT NULL,
            display_name text NOT NULL,
            unit_price_vnd bigint NOT NULL CHECK (unit_price_vnd > 0),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'INACTIVE')),
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, merchant_id, sku),
            FOREIGN KEY (session_id, merchant_id) REFERENCES merchants (session_id, id)
        );
        CREATE INDEX ix_catalog_items_session_merchant_status
            ON catalog_items (session_id, merchant_id, status);

        CREATE TABLE bills (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            merchant_id uuid NOT NULL,
            period_key text NOT NULL,
            amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
            status text NOT NULL CHECK (status IN ('UNPAID', 'PAID')),
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            paid_at timestamptz,
            seed_paid boolean NOT NULL DEFAULT false,
            PRIMARY KEY (session_id, id),
            FOREIGN KEY (session_id, merchant_id) REFERENCES merchants (session_id, id)
        );
        CREATE INDEX ix_bills_session_status_period
            ON bills (session_id, status, period_key);

        CREATE TABLE carts (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            merchant_id uuid NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version > 0),
            status text NOT NULL CHECK (status IN ('OPEN', 'CHECKED_OUT', 'CANCELLED')),
            total_vnd bigint NOT NULL CHECK (total_vnd >= 0),
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (session_id, id),
            FOREIGN KEY (session_id, merchant_id) REFERENCES merchants (session_id, id)
        );

        CREATE TABLE cart_items (
            session_id uuid NOT NULL,
            cart_id uuid NOT NULL,
            catalog_item_id uuid NOT NULL,
            quantity integer NOT NULL CHECK (quantity > 0),
            quoted_unit_price_vnd bigint NOT NULL CHECK (quoted_unit_price_vnd > 0),
            catalog_version integer NOT NULL CHECK (catalog_version > 0),
            PRIMARY KEY (session_id, cart_id, catalog_item_id),
            FOREIGN KEY (session_id, cart_id) REFERENCES carts (session_id, id),
            FOREIGN KEY (session_id, catalog_item_id) REFERENCES catalog_items (session_id, id)
        );

        CREATE TABLE conversations (
            session_id uuid NOT NULL REFERENCES demo_sessions (id),
            id uuid NOT NULL,
            status text NOT NULL CHECK (status IN ('ACTIVE', 'CLOSED')),
            active_turn_id uuid,
            active_turn_started_at timestamptz,
            state_data jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (session_id, id)
        );

        CREATE TABLE messages (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            conversation_id uuid NOT NULL,
            role text NOT NULL CHECK (role IN ('USER', 'ASSISTANT')),
            content_redacted text NOT NULL,
            draft_id uuid,
            draft_version integer,
            transaction_id uuid,
            correlation_id uuid NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (session_id, id),
            FOREIGN KEY (session_id, conversation_id) REFERENCES conversations (session_id, id)
        );
        CREATE INDEX ix_messages_session_conv_created
            ON messages (session_id, conversation_id, created_at, id);

        CREATE TABLE security_events (
            id uuid PRIMARY KEY,
            session_id uuid REFERENCES demo_sessions (id),
            correlation_id uuid NOT NULL,
            source text NOT NULL CHECK (
                source IN ('API', 'AGENT', 'TOOL_GATEWAY', 'AGENT_SHIELD', 'LEDGER', 'SYSTEM')
            ),
            action text NOT NULL CHECK (
                action IN (
                    'TURN_RECORDED',
                    'DRAFT_PREPARED',
                    'POLICY_EVALUATED',
                    'CONFIRMATION_FINALIZED',
                    'LEDGER_COMMITTED'
                )
            ),
            decision text CHECK (decision IN ('ALLOW', 'BLOCK', 'REVIEW') OR decision IS NULL),
            reason_code text,
            policy_version text,
            snapshot_hash bytea CHECK (snapshot_hash IS NULL OR octet_length(snapshot_hash) = 32),
            transaction_id uuid,
            safe_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL
        );
        CREATE INDEX ix_security_events_session_created_desc
            ON security_events (session_id, created_at DESC, id DESC);
        CREATE INDEX ix_security_events_session_correlation
            ON security_events (session_id, correlation_id);

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                REVOKE CREATE ON SCHEMA public FROM PUBLIC;
                REVOKE CREATE ON SCHEMA public FROM trustpay_runtime;
                GRANT USAGE ON SCHEMA public TO trustpay_runtime;
                GRANT SELECT ON
                    alembic_version,
                    demo_sessions,
                    session_usage,
                    wallets,
                    contacts,
                    merchants,
                    catalog_items,
                    bills,
                    carts,
                    cart_items,
                    conversations,
                    messages,
                    security_events
                TO trustpay_runtime;
                GRANT INSERT ON
                    demo_sessions,
                    session_usage,
                    wallets,
                    contacts,
                    merchants,
                    catalog_items,
                    bills,
                    carts,
                    cart_items,
                    conversations,
                    messages,
                    security_events
                TO trustpay_runtime;
                GRANT UPDATE (status, revoked_at) ON demo_sessions TO trustpay_runtime;
                GRANT UPDATE (
                    llm_turns,
                    stt_requests,
                    pin_attempt_count,
                    pin_window_started_at,
                    updated_at
                ) ON session_usage TO trustpay_runtime;
                GRANT UPDATE (balance_vnd, version, status) ON wallets TO trustpay_runtime;
                GRANT UPDATE (
                    active_turn_id,
                    active_turn_started_at,
                    state_data,
                    status,
                    updated_at
                ) ON conversations TO trustpay_runtime;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS security_events;
        DROP TABLE IF EXISTS messages;
        DROP TABLE IF EXISTS conversations;
        DROP TABLE IF EXISTS cart_items;
        DROP TABLE IF EXISTS carts;
        DROP TABLE IF EXISTS bills;
        DROP TABLE IF EXISTS catalog_items;
        DROP TABLE IF EXISTS merchants;
        DROP TABLE IF EXISTS contacts;
        DROP TABLE IF EXISTS wallets;
        DROP TABLE IF EXISTS session_usage;
        DROP TABLE IF EXISTS demo_sessions;
        """
    )

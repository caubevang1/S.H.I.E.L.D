"""Tiered Autonomy: standing mandates for electricity bill auto-pay (BR-31, T-22).

Revision ID: 0006_standing_mandates
Revises: 0005_daily_assistant_usage
"""

from alembic import op

revision: str = "0006_standing_mandates"
down_revision: str | None = "0005_daily_assistant_usage"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE standing_mandates (
            session_id uuid NOT NULL,
            id uuid NOT NULL,
            subject_id uuid NOT NULL,
            operation text NOT NULL CHECK (operation = 'PAY_BILL'),
            merchant_id uuid NOT NULL,
            bill_type text NOT NULL CHECK (bill_type = 'ELECTRICITY'),
            max_amount_vnd bigint NOT NULL CHECK (max_amount_vnd BETWEEN 1 AND 2000000),
            max_executions_per_bill integer NOT NULL DEFAULT 1
                CHECK (max_executions_per_bill = 1),
            status text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
            key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
            fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
            key_id text NOT NULL,
            nonce uuid NOT NULL UNIQUE,
            mac bytea NOT NULL CHECK (octet_length(mac) = 32),
            payload_schema_version integer NOT NULL CHECK (payload_schema_version = 1),
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (
                expires_at > created_at AND expires_at <= created_at + interval '30 days'
            ),
            revoked_at timestamptz,
            revoke_reason text CHECK (
                revoke_reason IS NULL OR revoke_reason IN ('USER_REVOKED', 'PIN_CHANGED')
            ),
            PRIMARY KEY (session_id, id),
            UNIQUE (session_id, key_digest),
            CONSTRAINT ck_standing_mandate_revoked CHECK (
                (status = 'REVOKED') = (revoked_at IS NOT NULL)
            ),
            FOREIGN KEY (session_id, subject_id) REFERENCES demo_sessions (id, subject_id),
            FOREIGN KEY (session_id, merchant_id) REFERENCES merchants (session_id, id)
        );
        CREATE UNIQUE INDEX uq_one_active_standing_mandate
            ON standing_mandates (session_id, merchant_id, bill_type)
            WHERE status = 'ACTIVE';

        ALTER TABLE confirmation_requests
            ADD COLUMN authorization_kind text NOT NULL DEFAULT 'PIN'
                CHECK (authorization_kind IN ('PIN', 'STANDING_MANDATE')),
            ADD COLUMN standing_mandate_id uuid,
            ADD CONSTRAINT ck_confirmation_authorization_kind CHECK (
                (authorization_kind = 'STANDING_MANDATE') = (standing_mandate_id IS NOT NULL)
            ),
            ADD CONSTRAINT ck_confirmation_standing_mandate_pay_bill CHECK (
                standing_mandate_id IS NULL OR operation = 'PAY_BILL'
            ),
            ADD CONSTRAINT fk_confirmation_standing_mandate
                FOREIGN KEY (session_id, standing_mandate_id)
                REFERENCES standing_mandates (session_id, id);

        ALTER TABLE security_events DROP CONSTRAINT security_events_action_check;
        ALTER TABLE security_events ADD CONSTRAINT security_events_action_check CHECK (
            action IN (
                'TURN_RECORDED',
                'DRAFT_PREPARED',
                'POLICY_EVALUATED',
                'CONFIRMATION_FINALIZED',
                'LEDGER_COMMITTED',
                'STANDING_MANDATE_ISSUED',
                'STANDING_MANDATE_REVOKED'
            )
        );

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_runtime') THEN
                GRANT SELECT, INSERT ON standing_mandates TO shield_runtime;
                GRANT UPDATE (status, revoked_at, revoke_reason)
                    ON standing_mandates TO shield_runtime;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM security_events
            WHERE action IN ('STANDING_MANDATE_ISSUED', 'STANDING_MANDATE_REVOKED');
        ALTER TABLE security_events DROP CONSTRAINT security_events_action_check;
        ALTER TABLE security_events ADD CONSTRAINT security_events_action_check CHECK (
            action IN (
                'TURN_RECORDED',
                'DRAFT_PREPARED',
                'POLICY_EVALUATED',
                'CONFIRMATION_FINALIZED',
                'LEDGER_COMMITTED'
            )
        );
        ALTER TABLE confirmation_requests
            DROP CONSTRAINT fk_confirmation_standing_mandate,
            DROP CONSTRAINT ck_confirmation_standing_mandate_pay_bill,
            DROP CONSTRAINT ck_confirmation_authorization_kind,
            DROP COLUMN standing_mandate_id,
            DROP COLUMN authorization_kind;
        DROP TABLE standing_mandates;
        """
    )

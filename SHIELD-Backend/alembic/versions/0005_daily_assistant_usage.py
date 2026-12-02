"""Reset registered users' assistant limits by the Vietnam calendar day.

Revision ID: 0005_daily_assistant_usage
Revises: 0004_production_accounts
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0005_daily_assistant_usage"
down_revision: str | None = "0004_production_accounts"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("session_usage", sa.Column("assistant_usage_day", sa.Date(), nullable=True))
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                GRANT UPDATE (assistant_usage_day) ON session_usage TO trustpay_runtime;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_column("session_usage", "assistant_usage_day")

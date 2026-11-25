"""M4 cart_items minimal DML grants for quote_cart and PATCH /drafts/{id}.

Revision ID: 0003_m4_cart_items_grants
Revises: 0002_m2_protected_transfer
Create Date: 2026-11-28 08:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_m4_cart_items_grants"
down_revision: str | Sequence[str] | None = "0002_m2_protected_transfer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
                GRANT UPDATE (quantity, quoted_unit_price_vnd, catalog_version)
                    ON cart_items TO trustpay_runtime;
                GRANT DELETE ON cart_items TO trustpay_runtime;
                GRANT UPDATE (status) ON merchants TO trustpay_runtime;
                GRANT UPDATE (status) ON catalog_items TO trustpay_runtime;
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
                REVOKE UPDATE (status) ON catalog_items FROM trustpay_runtime;
                REVOKE UPDATE (status) ON merchants FROM trustpay_runtime;
                REVOKE DELETE ON cart_items FROM trustpay_runtime;
                REVOKE UPDATE (quantity, quoted_unit_price_vnd, catalog_version)
                    ON cart_items FROM trustpay_runtime;
            END IF;
        END
        $$;
        """
    )

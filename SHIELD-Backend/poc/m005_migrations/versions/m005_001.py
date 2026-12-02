"""Create the disposable M0-05 transfer schema."""

from pathlib import Path

from alembic import op

revision = "m005_001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema = Path(__file__).with_name("m005_001.sql").read_text(encoding="utf-8")
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(schema, prepare=False)


def downgrade() -> None:
    raise RuntimeError("Discard the disposable M0-05 cluster instead of downgrading it")

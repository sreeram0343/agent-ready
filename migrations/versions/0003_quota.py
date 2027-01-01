"""Reserve budget atomically with a closed-by-default operator switch."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    table = op.create_table(
        "ai_control",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("enabled", sa.Integer, nullable=False),
    )
    op.bulk_insert(table, [{"id": 1, "enabled": 0}])
    op.create_table(
        "ai_reservations",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("day", sa.String(10), nullable=False, index=True),
        sa.Column("tokens", sa.Integer, nullable=False),
        sa.Column("active", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ai_reservations")
    op.drop_table("ai_control")

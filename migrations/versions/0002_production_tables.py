"""Add daily LLM usage ledger and shareable report permalinks tables."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table(
        "daily_llm_usage",
        sa.Column("day", sa.String(10), primary_key=True),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "llm_usage_ledger",
        sa.Column("day", sa.String(10), primary_key=True),
        sa.Column("route", sa.String(64), primary_key=True),
        sa.Column("requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0"),
    )
    op.create_table(
        "shared_reports",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("target", sa.String(2048), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
    )
    op.create_index("ix_shared_reports_expires_at", "shared_reports", ["expires_at"])


def downgrade() -> None:
    op.drop_table("shared_reports")
    op.drop_table("llm_usage_ledger")
    op.drop_table("daily_llm_usage")

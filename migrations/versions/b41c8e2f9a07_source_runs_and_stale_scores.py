"""source runs, stale scores, detail freshness

Revision ID: b41c8e2f9a07
Revises: 7da090edf273
Create Date: 2026-12-06 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b41c8e2f9a07"
down_revision: str | Sequence[str] | None = "7da090edf273"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "source_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("inserted", sa.Integer(), nullable=False),
        sa.Column("updated", sa.Integer(), nullable=False),
        sa.Column("unchanged", sa.Integer(), nullable=False),
        sa.Column("seen_without_details", sa.Integer(), nullable=False),
        sa.Column("archived", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.Column("matches_created", sa.Integer(), nullable=False),
        sa.Column("matches_marked_changed", sa.Integer(), nullable=False),
        sa.Column("errors", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("blocked", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_runs")),
    )
    op.create_index(
        "ix_source_runs_source_started_at", "source_runs", ["source", "started_at"], unique=False
    )
    op.add_column(
        "vacancies", sa.Column("content_checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_vacancies_source_last_seen_at", "vacancies", ["source", "last_seen_at"], unique=False
    )
    op.add_column(
        "matches",
        sa.Column("score_stale", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("matches", "score_stale")
    op.drop_index("ix_vacancies_source_last_seen_at", table_name="vacancies")
    op.drop_column("vacancies", "content_checked_at")
    op.drop_index("ix_source_runs_source_started_at", table_name="source_runs")
    op.drop_table("source_runs")

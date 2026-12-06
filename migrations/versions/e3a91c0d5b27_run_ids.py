"""run ids on source runs and judge decisions

Revision ID: e3a91c0d5b27
Revises: b41c8e2f9a07
Create Date: 2026-12-06 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3a91c0d5b27"
down_revision: str | Sequence[str] | None = "b41c8e2f9a07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # NULL for rows stored before this: no run id was kept for them.
    op.add_column("source_runs", sa.Column("run_id", sa.String(length=36), nullable=True))
    op.add_column("judge_decisions", sa.Column("run_id", sa.String(length=36), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("judge_decisions", "run_id")
    op.drop_column("source_runs", "run_id")

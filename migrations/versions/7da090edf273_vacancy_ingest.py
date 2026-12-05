"""vacancy ingest: content hash, last seen, archive, changed badge

Revision ID: 7da090edf273
Revises: 9d7abba51cf5
Create Date: 2026-12-05 23:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7da090edf273"
down_revision: str | Sequence[str] | None = "9d7abba51cf5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # NULL for rows stored before ingest: the next sighting fills it.
    op.add_column("vacancies", sa.Column("content_hash", sa.String(length=64), nullable=True))
    # Existing rows count as seen now, so they are not archived the day this ships.
    op.add_column(
        "vacancies",
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column("vacancies", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "matches", sa.Column("vacancy_changed_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("matches", "vacancy_changed_at")
    op.drop_column("vacancies", "archived_at")
    op.drop_column("vacancies", "last_seen_at")
    op.drop_column("vacancies", "content_hash")

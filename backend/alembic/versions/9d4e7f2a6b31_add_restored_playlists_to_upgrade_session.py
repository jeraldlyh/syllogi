"""add-restored-playlists-to-upgrade-session

Revision ID: 9d4e7f2a6b31
Revises: 8c4e2a7b9d1f
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9d4e7f2a6b31"
down_revision: str | Sequence[str] | None = "8c4e2a7b9d1f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "upgradesession",
        sa.Column(
            "restored_playlists",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("upgradesession", "restored_playlists")

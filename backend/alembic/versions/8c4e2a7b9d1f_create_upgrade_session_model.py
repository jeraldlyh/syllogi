"""create-upgrade-session-model

Revision ID: 8c4e2a7b9d1f
Revises: 3b7e1f9c2a4d
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8c4e2a7b9d1f"
down_revision: str | Sequence[str] | None = "3b7e1f9c2a4d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "upgradesession",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "path",
            sqlmodel.sql.sqltypes.AutoString(length=1024),
            nullable=False,
        ),
        sa.Column(
            "artist_name",
            sqlmodel.sql.sqltypes.AutoString(length=512),
            nullable=False,
        ),
        sa.Column(
            "track_name",
            sqlmodel.sql.sqltypes.AutoString(length=512),
            nullable=False,
        ),
        sa.Column(
            "album_name",
            sqlmodel.sql.sqltypes.AutoString(length=512),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "downloading",
                "completed",
                "failed",
                name="upgradesessionstatus",
            ),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "error_message",
            sqlmodel.sql.sqltypes.AutoString(length=1024),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_upgradesession_path"), "upgradesession", ["path"], unique=False
    )
    op.create_index(
        op.f("ix_upgradesession_status"), "upgradesession", ["status"], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_upgradesession_status"), table_name="upgradesession")
    op.drop_index(op.f("ix_upgradesession_path"), table_name="upgradesession")
    op.drop_table("upgradesession")

    bind = op.get_bind()

    if bind.dialect.name == "postgresql":
        sa.Enum(name="upgradesessionstatus").drop(bind, checkfirst=True)

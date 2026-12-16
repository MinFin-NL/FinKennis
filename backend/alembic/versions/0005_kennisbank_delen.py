"""kennisbank delen

Revision ID: 5e1a7c3b9d24
Revises: 2d9b4e7f1c58
Create Date: 2026-12-15 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "5e1a7c3b9d24"
down_revision: str | None = "2d9b4e7f1c58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kennisbank_lid",
        sa.Column("kennisbank_id", sa.Uuid(), nullable=False),
        sa.Column("sub", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("naam", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["kennisbank_id"], ["kennisbank.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("kennisbank_id", "sub"),
    )
    op.create_index("ix_kennisbank_lid_sub", "kennisbank_lid", ["sub"])
    op.add_column("kennisbank", sa.Column("owner_naam", sa.String(length=255), nullable=True))
    op.add_column("gesprek", sa.Column("owner_naam", sa.String(length=255), nullable=True))
    op.add_column("bericht", sa.Column("auteur_naam", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("bericht", "auteur_naam")
    op.drop_column("gesprek", "owner_naam")
    op.drop_column("kennisbank", "owner_naam")
    op.drop_index("ix_kennisbank_lid_sub", table_name="kennisbank_lid")
    op.drop_table("kennisbank_lid")

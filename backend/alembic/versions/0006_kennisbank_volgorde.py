"""kennisbank volgorde

Revision ID: 7b4d2f9e6a13
Revises: 5e1a7c3b9d24
Create Date: 2026-12-16 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7b4d2f9e6a13"
down_revision: str | None = "5e1a7c3b9d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kennisbank_volgorde",
        sa.Column("sub", sa.String(length=255), nullable=False),
        sa.Column("kennisbank_id", sa.Uuid(), nullable=False),
        sa.Column("positie", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["kennisbank_id"], ["kennisbank.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("sub", "kennisbank_id"),
    )
    op.create_index(
        "ix_kennisbank_volgorde_kennisbank_id", "kennisbank_volgorde", ["kennisbank_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_kennisbank_volgorde_kennisbank_id", table_name="kennisbank_volgorde")
    op.drop_table("kennisbank_volgorde")

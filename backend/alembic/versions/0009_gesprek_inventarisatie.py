"""gesprek over een inventarisatie

Revision ID: 5d1a7c3e9b60
Revises: 9e2f6b4c8a15
Create Date: 2026-12-30 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "5d1a7c3e9b60"
down_revision: str | None = "9e2f6b4c8a15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("gesprek", sa.Column("inventarisatie_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_gesprek_inventarisatie",
        "gesprek",
        "inventarisatie",
        ["inventarisatie_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_gesprek_inventarisatie_id", "gesprek", ["inventarisatie_id"])


def downgrade() -> None:
    # Zonder de kolom zouden dit gewone gesprekken lijken, met bronnen die daar niet kloppen.
    op.execute("DELETE FROM gesprek WHERE inventarisatie_id IS NOT NULL")
    op.drop_index("ix_gesprek_inventarisatie_id", table_name="gesprek")
    op.drop_constraint("fk_gesprek_inventarisatie", "gesprek", type_="foreignkey")
    op.drop_column("gesprek", "inventarisatie_id")

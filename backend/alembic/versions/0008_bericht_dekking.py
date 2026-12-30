"""bericht dekking

Revision ID: 9e2f6b4c8a15
Revises: 3c8e5a1f7d42
Create Date: 2026-12-30 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "9e2f6b4c8a15"
down_revision: str | None = "3c8e5a1f7d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bericht", sa.Column("dekking", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("bericht", "dekking")

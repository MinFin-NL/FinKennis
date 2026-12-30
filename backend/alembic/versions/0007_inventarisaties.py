"""inventarisaties

Revision ID: 3c8e5a1f7d42
Revises: 7b4d2f9e6a13
Create Date: 2026-12-30 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "3c8e5a1f7d42"
down_revision: str | None = "7b4d2f9e6a13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUS = postgresql.ENUM(
    "wachtrij", "verwerken", "gereed", "fout", name="document_status", create_type=False
)


def upgrade() -> None:
    op.create_table(
        "inventarisatie",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kennisbank_id", sa.Uuid(), nullable=False),
        sa.Column("owner_sub", sa.String(length=255), nullable=False),
        sa.Column("owner_naam", sa.String(length=255), nullable=True),
        sa.Column("vraag", sa.Text(), nullable=False),
        sa.Column("titel", sa.String(length=200), nullable=False),
        sa.Column("zoekopdracht", sa.Text(), nullable=False),
        sa.Column("kolommen", postgresql.JSONB(), nullable=False),
        sa.Column("status", STATUS, nullable=False),
        sa.Column("foutmelding", sa.Text(), nullable=True),
        sa.Column("pogingen", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["kennisbank_id"], ["kennisbank.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_inventarisatie_kennisbank_id", "inventarisatie", ["kennisbank_id"])
    op.create_index("ix_inventarisatie_status", "inventarisatie", ["status"])
    op.create_table(
        "inventarisatie_document",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inventarisatie_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("bestandsnaam", sa.String(length=500), nullable=False),
        sa.Column("status", STATUS, nullable=False),
        sa.Column("foutmelding", sa.Text(), nullable=True),
        sa.Column("pogingen", sa.Integer(), server_default="0", nullable=False),
        sa.Column("secties_klaar", sa.Integer(), server_default="0", nullable=False),
        sa.Column("secties_totaal", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tussenstand", postgresql.JSONB(), nullable=True),
        sa.ForeignKeyConstraint(["inventarisatie_id"], ["inventarisatie.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="SET NULL"),
    )
    for kolom in ("inventarisatie_id", "document_id", "status"):
        op.create_index(f"ix_inventarisatie_document_{kolom}", "inventarisatie_document", [kolom])
    op.create_table(
        "vermelding",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("inventarisatie_document_id", sa.Uuid(), nullable=False),
        sa.Column("volgnummer", sa.Integer(), nullable=False),
        sa.Column("waarden", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("citaat", sa.Text(), nullable=False),
        sa.Column("citaat_gevonden", sa.Boolean(), nullable=False),
        sa.Column("pagina", sa.Integer(), nullable=True),
        sa.Column("groep", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["inventarisatie_document_id"], ["inventarisatie_document.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_vermelding_inventarisatie_document_id", "vermelding", ["inventarisatie_document_id"]
    )


def downgrade() -> None:
    op.drop_table("vermelding")
    op.drop_table("inventarisatie_document")
    op.drop_table("inventarisatie")

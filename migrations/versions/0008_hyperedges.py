"""phase 4: collective hyperedges justified by event claims

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-14 01:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hyperedges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("signature", sa.String(length=200), nullable=False),
        sa.Column("event_id", sa.UUID(), nullable=False),
        sa.Column("interaction_type", sa.String(length=32), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("member_ids", postgresql.ARRAY(sa.UUID()), server_default="{}", nullable=False),
        sa.Column("roles", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("claim_ids", postgresql.ARRAY(sa.UUID()), server_default="{}", nullable=False),
        sa.Column("document_ids", postgresql.ARRAY(sa.UUID()), server_default="{}", nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_from", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("recorded_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "epistemic_status",
            postgresql.ENUM(
                "verified_fact",
                "reported_claim",
                "inference",
                "hypothesis",
                "prediction",
                name="epistemic_status",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_hyperedges_event_id", "hyperedges", ["event_id"])
    op.create_index("ix_hyperedges_interaction_type", "hyperedges", ["interaction_type"])
    op.create_index(
        "uq_hyperedges_open_signature",
        "hyperedges",
        ["signature"],
        unique=True,
        postgresql_where=sa.text("recorded_to IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_hyperedges_open_signature", table_name="hyperedges")
    op.drop_index("ix_hyperedges_interaction_type", table_name="hyperedges")
    op.drop_index("ix_hyperedges_event_id", table_name="hyperedges")
    op.drop_table("hyperedges")

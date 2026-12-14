"""phase 2: event reclassification columns and faction hypotheses

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-13 20:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("prior_category", sa.String(length=64), nullable=True))
    op.add_column(
        "events",
        sa.Column(
            "categories",
            postgresql.ARRAY(sa.String(length=64)),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("events", sa.Column("tone", sa.String(length=16), nullable=True))
    op.add_column("events", sa.Column("tone_score", sa.Float(), nullable=True))
    op.create_table(
        "faction_hypotheses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("signature", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("member_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column("central_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column("claim_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column("event_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column("cohesion", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("recorded_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("method", sa.String(length=64), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_faction_open_signature",
        "faction_hypotheses",
        ["signature"],
        unique=True,
        postgresql_where=sa.text("recorded_to IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_faction_open_signature", table_name="faction_hypotheses")
    op.drop_table("faction_hypotheses")
    op.drop_column("events", "tone_score")
    op.drop_column("events", "tone")
    op.drop_column("events", "categories")
    op.drop_column("events", "prior_category")

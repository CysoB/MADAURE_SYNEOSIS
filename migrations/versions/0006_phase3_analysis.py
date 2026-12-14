"""phase 3: correlations, classification jobs, quality runs

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13 23:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("llm_category", sa.String(length=64), nullable=True))
    op.add_column(
        "faction_hypotheses",
        sa.Column("detail", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.create_table(
        "event_correlations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("signature", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("left_event_id", sa.UUID(), nullable=False),
        sa.Column("right_event_id", sa.UUID(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("shared_entity_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.Column("source_ids", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("claim_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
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
        sa.Column("method", sa.String(length=64), nullable=False),
        sa.Column("recorded_from", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("recorded_to", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["left_event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["right_event_id"], ["events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_correlations_kind", "event_correlations", ["kind"])
    op.create_index("ix_event_correlations_left_event_id", "event_correlations", ["left_event_id"])
    op.create_index("ix_event_correlations_right_event_id", "event_correlations", ["right_event_id"])
    op.create_index(
        "uq_correlation_open_signature",
        "event_correlations",
        ["signature"],
        unique=True,
        postgresql_where=sa.text("recorded_to IS NULL"),
    )
    op.create_table(
        "analysis_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("processed", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.Column("errors", sa.Integer(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analysis_jobs_kind", "analysis_jobs", ["kind"])
    op.create_table(
        "quality_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("quality_runs")
    op.drop_index("ix_analysis_jobs_kind", table_name="analysis_jobs")
    op.drop_table("analysis_jobs")
    op.drop_index("uq_correlation_open_signature", table_name="event_correlations")
    op.drop_index("ix_event_correlations_right_event_id", table_name="event_correlations")
    op.drop_index("ix_event_correlations_left_event_id", table_name="event_correlations")
    op.drop_index("ix_event_correlations_kind", table_name="event_correlations")
    op.drop_table("event_correlations")
    op.drop_column("faction_hypotheses", "detail")
    op.drop_column("events", "llm_category")

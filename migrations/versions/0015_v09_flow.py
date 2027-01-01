"""v0.9: settings of the ingestion, calibrations, priority and hold of a document, user control
of a source, proposed sources, missing indexes

Revision ID: 0015
Revises: 0014
Create Date: 2027-01-01 16:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
NEW = ("flow_settings", "calibrations", "source_proposals")


def _at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    op.create_table(
        "flow_settings",
        sa.Column("id", sa.Integer, primary_key=True),
        _at(),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("values", JSONB, nullable=False),
        sa.Column("changes", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_table(
        "calibrations",
        sa.Column("id", sa.Integer, primary_key=True),
        _at(),
        sa.Column("machine", JSONB, nullable=False),
        sa.Column("steps", JSONB, nullable=False),
        sa.Column("seconds", sa.Float, nullable=False),
    )
    op.create_table(
        "source_proposals",
        sa.Column("id", sa.String(160), primary_key=True),
        _at(),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "documents", sa.Column("priority", sa.SmallInteger, nullable=False, server_default="1")
    )
    op.add_column("documents", sa.Column("hold", sa.String(24)))
    op.add_column(
        "sources",
        sa.Column("control", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index(
        "ix_chunks_to_embed",
        "chunks",
        ["document_id"],
        postgresql_where=sa.text("embedding IS NULL"),
    )
    op.create_index("ix_documents_collected_at", "documents", ["collected_at"])
    op.create_index("ix_ingest_runs_started_at", "ingest_runs", ["started_at"])
    op.create_index(
        "ix_outbox_waiting", "outbox", ["id"], postgresql_where=sa.text("processed_at IS NULL")
    )
    for name in NEW:
        for role in ("synoesis_ro", "synoesis_reader"):
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"GRANT SELECT ON {name} TO {role}; END IF; END $$"
            )


def downgrade() -> None:
    op.drop_index("ix_outbox_waiting", table_name="outbox")
    op.drop_index("ix_ingest_runs_started_at", table_name="ingest_runs")
    op.drop_index("ix_documents_collected_at", table_name="documents")
    op.drop_index("ix_chunks_to_embed", table_name="chunks")
    op.drop_column("sources", "control")
    op.drop_column("documents", "hold")
    op.drop_column("documents", "priority")
    for name in reversed(NEW):
        op.drop_table(name)

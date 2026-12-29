"""v0.8: versions of a document, claims withdrawn by their source, prompt cache of the provider

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-29 02:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_versions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "document_id",
            UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("replaced_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text),
        sa.Column("diff", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    op.add_column("documents", sa.Column("retracted_at", sa.DateTime(timezone=True)))
    op.add_column("documents", sa.Column("recheck_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_documents_recheck_at",
        "documents",
        ["recheck_at"],
        postgresql_where=sa.text("recheck_at IS NOT NULL"),
    )
    op.add_column("claims", sa.Column("withdrawn_at", sa.DateTime(timezone=True)))
    op.add_column("chunks", sa.Column("chunker_version", sa.String(16)))
    op.add_column(
        "llm_usage", sa.Column("cached_tokens", sa.Integer, nullable=False, server_default="0")
    )
    # The read-only role of the agents sees the new table like the others.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'synoesis_ro') THEN "
        "GRANT SELECT ON document_versions TO synoesis_ro; END IF; END $$"
    )


def downgrade() -> None:
    op.drop_column("llm_usage", "cached_tokens")
    op.drop_column("chunks", "chunker_version")
    op.drop_column("claims", "withdrawn_at")
    op.drop_index("ix_documents_recheck_at", table_name="documents")
    op.drop_column("documents", "recheck_at")
    op.drop_column("documents", "retracted_at")
    op.drop_index("ix_document_versions_document_id", table_name="document_versions")
    op.drop_table("document_versions")

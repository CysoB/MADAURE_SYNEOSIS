"""v0.6: queued investigations, local translations, typed contradictions, entity merges,
weak signals, narratives, annotation history

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25 14:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.engine import make_url

from synoesis.core.config import get_settings

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.func.now()
EMPTY = sa.text("'{}'::jsonb")
NO_ITEMS = sa.text("'[]'::jsonb")
TABLES = ("translations", "entity_merges", "weak_signals", "narratives", "annotations")


def _id() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True)


def _ts(name: str, nullable: bool = True, now: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=NOW if now else None
    )


def upgrade() -> None:
    op.add_column("investigations", _ts("not_before"))
    op.add_column("investigations", sa.Column("queue_reason", sa.Text()))
    op.add_column("investigations", sa.Column("checkpoint", JSONB()))
    op.add_column("investigations", sa.Column("confidence_version", sa.String(16)))
    op.add_column(
        "contradictions",
        sa.Column("kind", sa.String(16), nullable=False, server_default="statement"),
    )
    op.add_column(
        "contradictions",
        sa.Column("detector", sa.String(32), nullable=False, server_default="nli"),
    )
    op.add_column(
        "contradictions", sa.Column("detail", JSONB(), nullable=False, server_default=EMPTY)
    )

    op.create_table(
        "translations",
        sa.Column("text_sha256", sa.String(64), primary_key=True),
        sa.Column("target", sa.String(8), primary_key=True),
        sa.Column("source_language", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("version", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("missing", JSONB(), nullable=False, server_default=NO_ITEMS),
        _ts("created_at", nullable=False, now=True),
    )

    op.create_table(
        "entity_merges",
        _id(),
        sa.Column("kept_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("merged_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False, server_default=EMPTY),
        _ts("created_at", nullable=False, now=True),
        _ts("undone_at"),
    )

    op.create_table(
        "weak_signals",
        _id(),
        sa.Column("kind", sa.String(24), nullable=False, index=True),
        sa.Column("key", sa.String(300), nullable=False, unique=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("country_code", sa.String(2)),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("detail", JSONB(), nullable=False, server_default=EMPTY),
        sa.Column("document_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("event_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        _ts("first_seen", nullable=False),
        _ts("last_seen", nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="new", index=True),
        sa.Column("note", sa.Text()),
        sa.Column(
            "watchlist_id",
            UUID(as_uuid=True),
            sa.ForeignKey("watchlists.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "scenario_id", UUID(as_uuid=True), sa.ForeignKey("scenarios.id", ondelete="SET NULL")
        ),
        _ts("decided_at"),
        _ts("created_at", nullable=False, now=True),
    )

    op.create_table(
        "narratives",
        _id(),
        sa.Column("key", sa.String(64), nullable=False, unique=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_model", sa.String(128)),
        sa.Column("claim_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("document_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("event_ids", ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("sources", JSONB(), nullable=False, server_default=NO_ITEMS),
        sa.Column("coordination", JSONB()),
        _ts("first_at", nullable=False),
        _ts("last_at", nullable=False),
        _ts("computed_at", nullable=False, now=True),
    )

    op.create_table(
        "annotations",
        _id(),
        sa.Column("queue", sa.String(24), nullable=False, index=True),
        sa.Column("item_id", sa.String(128), nullable=False),
        sa.Column("answer", JSONB(), nullable=False),
        sa.Column("previous", JSONB(), nullable=False, server_default=EMPTY),
        sa.Column("annotator", sa.String(128), nullable=False),
        _ts("at", nullable=False, now=True),
        _ts("undone_at"),
    )

    reader = make_url(get_settings().database_url_readonly).username
    names = ", ".join(TABLES)
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{reader}') THEN "
        f"GRANT SELECT ON {names} TO {reader}; END IF; END $$;"
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    for column in ("kind", "detector", "detail"):
        op.drop_column("contradictions", column)
    for column in ("not_before", "queue_reason", "checkpoint", "confidence_version"):
        op.drop_column("investigations", column)

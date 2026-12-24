"""v0.5: LLM quota state and task queue, local classifier, analyst labels, entity aliases,
source profiles, structured assessments, living briefs, coverage cache

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-24 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url

from synoesis.core.config import get_settings

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.func.now()
EMPTY = sa.text("'{}'::jsonb")


def _ts(name: str, nullable: bool = True, now: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=NOW if now else None
    )


def _json(name: str) -> sa.Column:
    return sa.Column(name, JSONB(), nullable=False, server_default=EMPTY)


def upgrade() -> None:
    op.create_table(
        "llm_model_state",
        sa.Column("provider", sa.String(32), primary_key=True),
        sa.Column("model", sa.String(128), primary_key=True),
        sa.Column("available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("limit_requests", sa.Integer()),
        sa.Column("remaining_requests", sa.Integer()),
        _ts("reset_requests_at"),
        sa.Column("limit_tokens", sa.Integer()),
        sa.Column("remaining_tokens", sa.Integer()),
        _ts("reset_tokens_at"),
        _ts("paused_until"),
        sa.Column("last_error", sa.Text()),
        _ts("observed_at", nullable=False, now=True),
    )
    op.create_table(
        "llm_tasks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("ref", sa.String(128), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        _json("payload"),
        sa.Column("last_error", sa.Text()),
        _ts("not_before"),
        _ts("created_at", nullable=False, now=True),
        _ts("started_at"),
        _ts("finished_at"),
    )
    op.create_index("ix_llm_tasks_next", "llm_tasks", ["status", "priority", "id"])
    op.create_index(
        "uq_llm_tasks_open",
        "llm_tasks",
        ["kind", "ref"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )

    for column in (
        sa.Column("plover_type", sa.String(16)),
        sa.Column("acled_type", sa.String(48)),
        sa.Column("category_confidence", sa.Float()),
        sa.Column("category_model", sa.String(128)),
        sa.Column("category_version", sa.String(64)),
    ):
        op.add_column("events", column)
    op.create_table(
        "event_labels",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.UUID(), sa.ForeignKey("events.id", ondelete="SET NULL")),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        sa.Column("language", sa.String(8)),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("previous_category", sa.String(64)),
        sa.Column("label_source", sa.String(16), nullable=False),  # analyst | llm
        sa.Column("model", sa.String(128)),
        sa.Column("model_version", sa.String(64)),
        sa.Column("actor", sa.String(128)),
        _ts("created_at", nullable=False, now=True),
        sa.UniqueConstraint("text_sha256", "label_source", name="uq_event_label_text"),
    )
    op.create_index("ix_event_labels_event_id", "event_labels", ["event_id"])
    op.create_table(
        "classifier_versions",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        sa.Column("weights", sa.LargeBinary(), nullable=False),
        _json("metrics"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        _ts("created_at", nullable=False, now=True),
    )

    op.create_table(
        "entity_aliases",
        sa.Column(
            "entity_id",
            sa.UUID(),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("alias_norm", sa.String(200), primary_key=True),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("language", sa.String(8)),
        sa.Column("origin", sa.String(16), nullable=False),  # wikidata | translit
        _ts("created_at", nullable=False, now=True),
    )
    op.create_index("ix_entity_aliases_norm", "entity_aliases", ["alias_norm"])

    op.add_column("sources", sa.Column("ownership", sa.String(24)))
    op.add_column("sources", _json("profile"))
    op.create_table(
        "source_profile_history",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "source_id",
            sa.String(128),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("field", sa.String(32), nullable=False),
        sa.Column("old_value", sa.Text()),
        sa.Column("new_value", sa.Text()),
        sa.Column("evidence", sa.Text()),
        sa.Column("actor", sa.String(128), nullable=False),
        _ts("at", nullable=False, now=True),
    )
    op.create_index("ix_source_profile_history_source", "source_profile_history", ["source_id"])

    op.add_column("investigations", sa.Column("assessment", JSONB()))
    op.add_column("investigations", sa.Column("ach", JSONB()))

    op.create_table(
        "watchlist_briefs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "watchlist_id",
            sa.UUID(),
            sa.ForeignKey("watchlists.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        _json("payload"),
        sa.Column("model", sa.String(128)),
        _ts("generated_at", nullable=False, now=True),
        sa.UniqueConstraint("watchlist_id", "version", name="uq_watchlist_brief_version"),
    )
    op.create_table(
        "event_coverage",
        sa.Column(
            "event_id",
            sa.UUID(),
            sa.ForeignKey("events.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("signature", sa.String(64), nullable=False),
        _json("payload"),
        _ts("computed_at", nullable=False, now=True),
    )

    reader = make_url(get_settings().database_url_readonly).username
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{reader}') THEN "
        "GRANT SELECT ON llm_model_state, llm_tasks, event_labels, classifier_versions, "
        "entity_aliases, source_profile_history, watchlist_briefs, event_coverage "
        f"TO {reader}; END IF; END $$;"
    )


def downgrade() -> None:
    for table in (
        "event_coverage",
        "watchlist_briefs",
        "source_profile_history",
        "entity_aliases",
        "classifier_versions",
        "event_labels",
        "llm_tasks",
        "llm_model_state",
    ):
        op.drop_table(table)
    for column in ("assessment", "ach"):
        op.drop_column("investigations", column)
    for column in ("ownership", "profile"):
        op.drop_column("sources", column)
    for column in (
        "plover_type",
        "acled_type",
        "category_confidence",
        "category_model",
        "category_version",
    ):
        op.drop_column("events", column)

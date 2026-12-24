"""v0.4: evaluation runs, Admiralty grading, answer audit, source registry sheet, briefs,
external reference forecasts

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24 02:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import make_url

from synoesis.core.config import get_settings

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.func.now()


def _ts(name: str, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=NOW if default else None,
    )


def upgrade() -> None:
    op.create_table(
        "eval_runs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tag", sa.String(64), nullable=False),
        sa.Column("suite", sa.String(32), nullable=False),
        sa.Column("metrics", JSONB(), nullable=False, server_default="{}"),
        sa.Column("items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(200)),
        sa.Column("prompt_version", sa.String(64)),
        _ts("at"),
    )
    op.create_index("ix_eval_runs_tag_suite", "eval_runs", ["tag", "suite", "at"])

    # Admiralty code: the two grades are stored apart.
    op.add_column("sources", sa.Column("reliability_grade", sa.String(1), server_default="F", nullable=False))
    op.add_column("sources", sa.Column("reliability_detail", JSONB(), server_default="{}", nullable=False))
    op.add_column("sources", _ts("reliability_at", nullable=True, default=False))
    op.add_column("claims", sa.Column("credibility", sa.SmallInteger()))
    op.add_column("claims", sa.Column("credibility_reason", sa.Text()))

    # Source registry sheet.
    for name, kind in (
        ("connector_type", sa.String(16)),
        ("endpoint", sa.Text()),
        ("terms_url", sa.Text()),
        ("quota_value", sa.Integer()),
        ("quota_period", sa.String(16)),
        ("auth_type", sa.String(32)),
        ("secret_ref", sa.String(64)),
        ("rights_policy", sa.String(16)),
        ("source_kind", sa.String(16)),
    ):
        op.add_column("sources", sa.Column(name, kind))
    op.create_table(
        "source_quota_usage",
        sa.Column("source_id", sa.String(128), sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("documents", sa.Column("connector_version", sa.String(64)))

    # Each passage carries its own injection mark, set once at ingestion.
    op.add_column("chunks", sa.Column("injection_suspected", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("chunks", sa.Column("injection_score", sa.Float(), server_default="0", nullable=False))
    op.add_column("chunks", sa.Column("injection_detector", sa.String(64)))
    op.execute(
        "UPDATE chunks c SET injection_suspected = d.injection_suspected, "
        "injection_score = d.injection_score, injection_detector = d.injection_detector "
        "FROM documents d WHERE d.id = c.document_id"
    )

    op.create_table(
        "answer_audit",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _ts("at"),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("route", JSONB(), nullable=False, server_default="{}"),
        sa.Column("plan_sha256", sa.String(64)),
        sa.Column("chunk_ids", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("output", JSONB(), nullable=False, server_default="{}"),
        sa.Column("verdicts", JSONB(), nullable=False, server_default="[]"),
        sa.Column("trace_id", sa.String(32)),
    )
    op.execute(
        "CREATE FUNCTION answer_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN RAISE EXCEPTION 'answer_audit is append-only'; END $$"
    )
    op.execute(
        "CREATE TRIGGER answer_audit_guard BEFORE UPDATE OR DELETE ON answer_audit "
        "FOR EACH ROW EXECUTE FUNCTION answer_audit_append_only()"
    )
    op.execute(
        "CREATE TRIGGER answer_audit_guard_truncate BEFORE TRUNCATE ON answer_audit "
        "FOR EACH STATEMENT EXECUTE FUNCTION answer_audit_append_only()"
    )

    op.create_table(
        "daily_briefs",
        sa.Column("id", sa.UUID(), primary_key=True),
        _ts("generated_at"),
        sa.Column("window_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", JSONB(), nullable=False, server_default="{}"),
        sa.Column("model", sa.String(128)),
    )
    op.create_index("ix_daily_briefs_generated_at", "daily_briefs", ["generated_at"])

    # Reference forecasts from other systems: never merged with `forecasts`.
    op.create_table(
        "external_forecasts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("run_id", sa.String(128), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("target_month", sa.Date(), nullable=False),
        sa.Column("expected_fatalities", sa.Float()),
        sa.Column("probability", sa.Float()),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        _ts("fetched_at"),
        sa.UniqueConstraint("provider", "run_id", "country_code", "target_month", name="uq_external_forecast"),
    )

    reader = make_url(get_settings().database_url_readonly).username
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{reader}') THEN "
        f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {reader}; "
        # Agents (read-only role) can never read the audit journal back.
        f"REVOKE ALL ON answer_audit FROM {reader}; END IF; END $$;"
    )


def downgrade() -> None:
    op.drop_table("external_forecasts")
    op.drop_table("daily_briefs")
    op.drop_table("answer_audit")
    op.execute("DROP FUNCTION answer_audit_append_only()")
    for column in ("injection_detector", "injection_score", "injection_suspected"):
        op.drop_column("chunks", column)
    op.drop_column("documents", "connector_version")
    op.drop_table("source_quota_usage")
    for column in (
        "source_kind", "rights_policy", "secret_ref", "auth_type", "quota_period", "quota_value",
        "terms_url", "endpoint", "connector_type", "reliability_at", "reliability_detail",
        "reliability_grade",
    ):
        op.drop_column("sources", column)
    op.drop_column("claims", "credibility_reason")
    op.drop_column("claims", "credibility")
    op.drop_table("eval_runs")

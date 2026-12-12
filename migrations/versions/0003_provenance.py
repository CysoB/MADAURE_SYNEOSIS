"""Provenance (extractor, model, prompt_version) on claims and relations.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "claims", sa.Column("extractor", sa.String(32), nullable=False, server_default="llm")
    )
    op.add_column("claims", sa.Column("prompt_version", sa.String(32)))
    op.create_index("ix_claims_extractor", "claims", ["extractor"])
    op.execute(
        "UPDATE claims SET extractor = CASE model WHEN 'fake' THEN 'fake' "
        "WHEN 'structured' THEN 'structured' ELSE 'llm' END"
    )
    op.add_column("relations", sa.Column("extractor", sa.String(32)))
    op.add_column("relations", sa.Column("model", sa.String(128)))
    op.add_column("relations", sa.Column("prompt_version", sa.String(32)))
    op.create_index("ix_relations_extractor", "relations", ["extractor"])


def downgrade() -> None:
    op.drop_index("ix_relations_extractor", "relations")
    for column in ("prompt_version", "model", "extractor"):
        op.drop_column("relations", column)
    op.drop_index("ix_claims_extractor", "claims")
    op.drop_column("claims", "prompt_version")
    op.drop_column("claims", "extractor")

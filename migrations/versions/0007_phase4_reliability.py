"""phase 4: keep the original lexical category and a classification status

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-14 00:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("lexical_category", sa.String(length=64), nullable=True))
    op.add_column(
        "events",
        sa.Column("category_status", sa.String(length=16), server_default="automatic", nullable=False),
    )
    op.execute("UPDATE events SET lexical_category = category WHERE lexical_category IS NULL")


def downgrade() -> None:
    op.drop_column("events", "category_status")
    op.drop_column("events", "lexical_category")

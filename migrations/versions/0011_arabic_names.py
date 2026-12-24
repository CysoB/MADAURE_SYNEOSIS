"""One Arabic spelling in the gazetteer index, as `norm_name` now writes it."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

FROM, TO = "ىیکةـ", "ييكه"  # tatweel has no counterpart: translate() removes it


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO geonames_names (name_norm, geonameid, kind)
        SELECT DISTINCT translate(name_norm, '{FROM}', '{TO}'), geonameid, kind
        FROM geonames_names WHERE name_norm ~ '[{FROM}]'
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(f"DELETE FROM geonames_names WHERE name_norm ~ '[{FROM}]'")


def downgrade() -> None:
    """The former spellings come back with `synoesis-enrich load-gazetteer`."""

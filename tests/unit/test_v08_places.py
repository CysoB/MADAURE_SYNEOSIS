"""Country supposed from a national outlet."""

from __future__ import annotations

import pytest

from synoesis.core.models import Source
from synoesis.enrich.geocode import PRECISION_RANK
from synoesis.enrich.relocate import SUPPOSED, home_country


@pytest.mark.parametrize(
    ("key", "country", "language", "kind", "expected"),
    [
        ("nhk-economy", "JP", "ja", "média", "JP"),
        ("ria-ru", "RU", "ru", "agence", "RU"),
        ("mosaiquefm-ar", "TN", "ar", "média", "TN"),
        ("nhk-world-radio-en", "JP", "en", "média", None),
        ("nhk-international", "JP", "ja", "média", None),
        ("france24-fr", "FR", "fr", "média", None),
        ("aljazeera-ar", "QA", "ar", "média", None),
        ("bbc-afrique", "GB", "fr", "média", None),
        ("lemonde-afrique", "FR", "fr", "média", None),
        ("tg-wafa-ar", "PS", "ar", "réseau social", None),
        ("semafor", None, "en", "média", None),
    ],
)
def test_home_country(key, country, language, kind, expected) -> None:
    source = Source(id=key, country=country, source_kind=kind)
    assert home_country(source, language) == expected


def test_a_supposed_country_gives_way_to_any_place_read_in_a_text() -> None:
    assert PRECISION_RANK.get(SUPPOSED, 0) < min(PRECISION_RANK.values())

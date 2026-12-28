from __future__ import annotations

from synoesis.core.config import Settings
from synoesis.enrich.runner import pass_size


def test_a_pass_follows_the_backlog_and_shrinks_without_memory() -> None:
    settings = Settings()
    assert pass_size(settings, 5000, 1000, available=4000) == 1000
    assert pass_size(settings, 400, 1000, available=4000) == 400
    assert pass_size(settings, 5000, 1000, available=600) == 250
    assert pass_size(settings, 0, 1000, available=600) == settings.docs_per_run_min

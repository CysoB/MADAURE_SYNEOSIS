"""Automatic end of probation: every criterion counts, a veto lasts."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from synoesis.ingest.core.probation_exit import History, failures, veto, vetoed

GOOD = History(days=20, runs=40, successes=38, documents=100, with_text=95, in_language=98)


def test_a_good_history_is_enough() -> None:
    assert failures(GOOD) == []


@pytest.mark.parametrize(
    "change",
    [
        {"days": 13}, {"runs": 9, "successes": 9}, {"successes": 35}, {"with_text": 79},
        {"in_language": 89}, {"duplicates": 51}, {"flagged": 1},
        {"documents": 9, "with_text": 9, "in_language": 9},
    ],
)  # fmt: skip
def test_each_criterion_blocks_alone(change: dict[str, int]) -> None:
    assert len(failures(replace(GOOD, **change))) == 1


def test_structured_feeds_are_not_asked_for_prose() -> None:
    assert failures(replace(GOOD, with_text=0, reads_text=False)) == []


def test_a_veto_puts_the_source_back_and_is_remembered() -> None:
    source = SimpleNamespace(id="x", status="active", profile={"owner": "y"})
    rows: list[object] = []
    veto(SimpleNamespace(add=rows.append), source)  # type: ignore[arg-type]
    assert source.status == "probation" and vetoed(source)  # type: ignore[arg-type]
    assert source.profile["owner"] == "y" and len(rows) == 1

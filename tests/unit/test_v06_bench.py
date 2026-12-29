"""An answer goes to the dataset, an undo takes it back, a frozen test set shows any change."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from synoesis.core.models import Annotation, AuditLog
from synoesis.eval import annotation
from synoesis.eval.foresight_suites import run_entities


class FakeSession:
    def __init__(self) -> None:
        self.rows: list = []

    def add(self, row) -> None:
        self.rows.append(row)

    def scalars(self, _query):
        live = [r for r in self.rows if isinstance(r, Annotation) and r.undone_at is None]
        return type("Result", (), {"first": lambda _: live[-1] if live else None})()


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    rows = [
        {"id": f"n{i}", "language": "fr", "claim": "c", "evidence": "e", "verdict": "supported",
         "label_source": "seed_auto", "validated": False, "split": "test" if i < 2 else "dev"}
        for i in range(4)
    ]  # fmt: skip
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (tmp_path / "nli_pairs.jsonl").write_text(text, encoding="utf-8")
    return tmp_path


def _row(directory: Path, item: str) -> dict:
    lines = (directory / "nli_pairs.jsonl").read_text(encoding="utf-8").splitlines()
    return next(r for r in map(json.loads, lines) if r["id"] == item)


def test_answer_then_undo(directory: Path) -> None:
    session = FakeSession()
    annotation.answer(session, "nli_pairs", "n1", "unsupported", "analyst", directory)
    row = _row(directory, "n1")
    assert (row["verdict"], row["validated"], row["annotator"]) == ("unsupported", True, "analyst")
    assert row["validated_at"]
    assert any(isinstance(r, AuditLog) for r in session.rows)
    annotation.undo_last(session, "analyst", directory)
    row = _row(directory, "n1")
    assert (row["verdict"], row["validated"]) == ("supported", False)
    with pytest.raises(ValueError, match="not an answer"):
        annotation.answer(session, "nli_pairs", "n1", "maybe", "analyst", directory)


def test_queue_starts_with_the_test_set_then_with_doubt(directory: Path) -> None:
    annotation.save_uncertainty({"n3": 0.9, "n2": 0.1, "n1": 0.5}, directory)
    order = [i["id"] for i in annotation.pending("nli_pairs", None, 10, directory)]
    assert order == ["n1", "n0", "n3", "n2"]


def test_entity_rules_never_join_two_different_actors() -> None:
    metrics = run_entities(None).metrics  # type: ignore[arg-type]
    assert metrics["precision"] == 1.0
    assert metrics["recall"] >= 0.9


def test_someone_unnamed_is_not_an_actor() -> None:
    from synoesis.enrich.known_names import is_actor_name

    assert not any(map(is_actor_name, ("Un suspect", "two soldiers", "A gunman", "Une femme")))
    assert all(map(is_actor_name, ("A Bola", "Des Moines Register", "UN Women")))


def test_every_precision_of_the_geocoder_is_accepted_by_the_api() -> None:
    from typing import get_args

    from synoesis.api.schemas import Precision

    assert {"point", "maritime", "city", "admin1", "country", "media"} == set(get_args(Precision))


def test_reader_search_may_ask_for_more_passages_than_an_answer() -> None:
    import inspect

    from synoesis.retrieval.hybrid_search import Retriever

    assert "limit" in inspect.signature(Retriever.retrieve).parameters

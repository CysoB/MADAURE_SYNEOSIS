"""Changes of the sources, answers kept, delays (B2 and B3)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from synoesis import prompts
from synoesis.agents.answer_cache import AnswerCache, cacheable, elements, time_to_live
from synoesis.agents.router import route
from synoesis.core import changes
from synoesis.eval.suites import ROUTING_NOW
from synoesis.ingest.core.scheduler import tightened
from synoesis.projections.changes import ChangeHandler

ANSWER: dict[str, Any] = {
    "flow": "research", "abstained": False, "degraded": None, "claims": [{"text": "x"}],
    "answer": "x", "usage": {"input_tokens": 900, "output_tokens": 100}, "latency_ms": 2000,
    "sources": [{"document_id": "d1", "source_id": "s1"}], "events": [{"event_id": "e1"}],
}  # fmt: skip


class FakeRedis:
    """The few commands the cache uses."""

    def __init__(self) -> None:
        self.rows: dict[str, Any] = {}

    def pipeline(self) -> FakeRedis:
        return self

    def execute(self) -> None: ...

    def expire(self, key: str, seconds: int) -> None: ...

    def get(self, key: str) -> Any:
        return self.rows.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.rows[key] = value

    def sadd(self, key: str, value: str) -> None:
        self.rows.setdefault(key, set()).add(value)

    def srem(self, key: str, value: str) -> None:
        self.rows.get(key, set()).discard(value)

    def smembers(self, key: str) -> set[str]:
        return set(self.rows.get(key, ()))

    def delete(self, key: str) -> int:
        return int(self.rows.pop(key, None) is not None)

    def scan_iter(self, pattern: str, count: int) -> list[str]:
        return [k for k in self.rows if k.startswith(pattern.rstrip("*"))]

    def hincrby(self, key: str, field: str, by: int) -> None:
        row = self.rows.setdefault(key, {})
        row[field] = row.get(field, 0) + by

    def hgetall(self, key: str) -> dict[str, int]:
        return dict(self.rows.get(key, {}))


def found(question: str, version: str = "v") -> dict[str, Any]:
    return elements(question, route(question, now=ROUTING_NOW), [], version, ROUTING_NOW)


@pytest.fixture
def cache() -> AnswerCache:
    return AnswerCache(FakeRedis(), embed=lambda text: [1.0, 0.0])


Q = "Résume les négociations entre l'Iran et les États-Unis"


@pytest.mark.parametrize(
    ("kind", "identifier", "payload"),
    [
        (changes.DOCUMENT_RETRACTED, "d1", {}),
        (changes.SOURCE_STATUS, "s1", {}),
        (changes.CLAIM_STATUS, "c1", {"document_id": "zz", "event_id": "e1"}),
        (changes.MODEL_VERSION, "local", {}),
    ],
)
def test_a_changed_proof_removes_the_kept_answer(
    cache: AnswerCache, monkeypatch: pytest.MonkeyPatch, kind: str, identifier: str,
    payload: dict[str, Any],
) -> None:  # fmt: skip
    monkeypatch.setattr("synoesis.projections.changes.correct_brief", lambda i: 0)
    assert cache.store(Q, found(Q), ANSWER, ["rss"])
    hit = cache.lookup(Q, found(Q))
    assert hit is not None and hit["cache"] == "exact"
    ChangeHandler(cache)(changes.DOCUMENT_RETRACTED, "another", {})
    assert cache.lookup(Q, found(Q)) is not None
    ChangeHandler(cache)(kind, identifier, payload)
    assert cache.lookup(Q, found(Q)) is None


def test_other_words_are_served_and_another_version_is_not(cache: AnswerCache) -> None:
    cache.store(Q, found(Q), ANSWER, ["rss"])
    other = "Fais le résumé des négociations entre l'Iran et les États-Unis"
    hit = cache.lookup(other, found(other))
    assert hit is not None and hit["cache"] == "semantic"
    assert cache.lookup(Q, found(Q, "w")) is None
    trap = "Résume les négociations entre l'Iran et l'Arabie saoudite"
    assert cache.lookup(trap, found(trap)) is None
    assert cache.metrics()["tokens_saved"] == 1000


@pytest.mark.parametrize(
    ("change", "channels"),
    [
        ({"abstained": True}, []),
        ({"degraded": "quota"}, []),
        ({"claims": []}, []),
        ({"flow": "judgment"}, []),
        ({}, ["imap"]),
    ],
)
def test_what_is_never_kept(change: dict[str, Any], channels: list[str]) -> None:
    assert not cacheable({**ANSWER, **change}, channels)
    assert cacheable(ANSWER, ["rss"])


def test_a_day_in_progress_is_kept_less_long_than_a_closed_period() -> None:
    today = time_to_live(found("Résume les attaques au Niger hier"), ROUTING_NOW)
    month = time_to_live(found("Résume les attaques au Niger ce mois-ci"), ROUTING_NOW)
    assert today < month


def test_agencies_are_read_every_half_hour_within_their_quota() -> None:
    def cfg(**more: Any) -> Any:
        fields = {
            "id": "a", "kind": "rss", "source_kind": "agence", "schedule": "46 */2 * * *",
            "quota_value": 200, "quota_period": "day", **more,
        }  # fmt: skip
        return SimpleNamespace(
            **fields, model_copy=lambda update: SimpleNamespace(**{**fields, **update})
        )

    configs = [
        cfg(), cfg(quota_value=20), cfg(source_kind="média"), cfg(id="b", source_kind="média"),
        cfg(kind="reliefweb"),
    ]  # fmt: skip
    got = [c.schedule for c in tightened(configs, {"b": 30})]
    assert got == ["16,46 * * * *", "46 */2 * * *", "46 */2 * * *", "46 * * * *", "46 */2 * * *"]


def test_every_prompt_is_a_file_with_a_version_and_the_trace_names_it() -> None:
    names = prompts.versions()
    assert len(names) >= 13
    system = prompts.load("research")
    assert prompts.name_of(system).startswith("research@")
    assert prompts.name_of("unknown text").startswith("other@")


def test_keys_left_out_by_the_model_are_empty_and_the_answer_is_not_guessed() -> None:
    from synoesis.agents.structured import parse_answer

    answer, trace = parse_answer('{"answer": "x", "claims": []}')
    assert answer is not None and answer.missing_information is None
    assert trace["repair"] == ["missing_information:absent", "sources:absent"]
    assert parse_answer('{"claims": []}')[0] is None


def test_the_instructions_are_the_same_text_at_each_call() -> None:
    a, b = (prompts.load("research").format(nonce=n) for n in ("ab" * 8, "cd" * 8))
    first, second = prompts.fixed_first(a, "question"), prompts.fixed_first(b, "question")
    assert first[0] == second[0] and first[1] != second[1]
    assert first[0].endswith("sources.")  # the format asked for stays the last thing read


@pytest.mark.parametrize("kind", [changes.DOCUMENT_UPDATED, changes.MODEL_VERSION])
def test_a_proof_changed_while_the_answer_is_written_keeps_it_out(
    cache: AnswerCache, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr("synoesis.projections.changes.correct_brief", lambda i: 0)
    monkeypatch.setattr("synoesis.projections.changes.session_scope", MagicMock())
    read_at = time.time()
    ChangeHandler(cache)(kind, "d1", {})  # nothing is kept yet: nothing to drop
    assert not cache.store(Q, found(Q), ANSWER, ["rss"], read_at)
    assert cache.lookup(Q, found(Q)) is None
    assert cache.store(Q, found(Q), ANSWER, ["rss"], time.time() + 1)  # read after the change


def test_an_answer_the_verifier_could_not_read_is_neither_shown_nor_kept() -> None:
    from synoesis.agents.graph import QAService
    from synoesis.agents.schemas import AnswerClaim, Citation, QAResponse, Tier

    def down(response: QAResponse) -> QAResponse:
        raise ConnectionError

    cite = Citation(
        chunk_id="c", document_id="d", title="t", url="https://x", source_id="s",
        reliability="B", excerpt="The ministers met in Algiers on Monday.",
    )  # fmt: skip
    written = AnswerClaim(text="A deal is done", epistemic_status="inference", citations=[cite])
    service = QAService.__new__(QAService)
    service.claim_check = down
    response = QAResponse(
        question="q", tier=Tier.T1, flow="research", answer="A deal is done", claims=[written],
        sources=[cite],
    )  # fmt: skip
    shown = service._checked(response)
    assert "A deal is done" not in shown.model_dump_json()
    assert cite.excerpt in shown.answer and shown.degraded
    assert not cacheable(shown.model_dump(mode="json"), ["rss"])

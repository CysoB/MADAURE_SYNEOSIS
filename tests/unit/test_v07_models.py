"""One copy of each model, one heavy task at a time, investigations first."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from filelock import Timeout

from synoesis.core import heavy, resources
from synoesis.models.engine import SPECS, Loaded, ModelHouse


def _house(monkeypatch: pytest.MonkeyPatch, memory: list[int], **kwargs: Any) -> ModelHouse:
    house = ModelHouse(**kwargs)
    monkeypatch.setattr(house, "memory_mb", lambda: memory[0] + 300 * len(house._models))
    return house


def test_the_oldest_model_leaves_when_memory_is_short(monkeypatch: pytest.MonkeyPatch) -> None:
    house = _house(monkeypatch, [100], max_mb=900)
    for age, name in enumerate(("embed", "rerank")):
        house._models[name] = Loaded(None, set(), used=float(age))
    house._tokenizers = {"xlmr": object()}
    house._make_room(SPECS["nli"], keep="nli")
    assert list(house._models) == ["rerank"]
    assert "xlmr" in house._tokenizers  # still used by the reranker


def test_idle_models_are_freed_with_their_tokenizer() -> None:
    house = ModelHouse(idle_s=60)
    house._models["nli"] = Loaded(None, set(), used=0.0)
    house._models["embed"] = Loaded(None, set(), used=100.0)
    house._tokenizers = {"mdeberta": object(), "xlmr": object()}
    assert house.sweep(now=120.0) == ["nli"]
    assert list(house._tokenizers) == ["xlmr"]


def test_a_task_waits_for_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resources, "available_mb", lambda: 900)
    reasons: list[str] = []
    with (
        pytest.raises(Timeout),
        heavy.heavy_task("x", tmp_path, wait=0.1, min_available_mb=1500, on_wait=reasons.append),
    ):
        pass
    assert reasons == [heavy.LOW_MEMORY]


def test_an_investigation_passes_between_two_items(tmp_path: Path) -> None:
    order: list[str] = []
    ask = resources.Need("enquête", "other", 1500, 1, resources.QUESTION, 0)
    wide = resources.Need("traduction", "translate", 1500, 1, resources.BACKLOG, 0)

    def investigate() -> None:
        with heavy.heavy_task("enquête", tmp_path, need=ask):
            order.append("enquête")
            assert heavy.running(tmp_path) == "enquête"

    with heavy.heavy_task("traduction", tmp_path, need=wide):
        thread = threading.Thread(target=investigate)
        thread.start()
        time.sleep(1.2)
        assert order == []
        assert heavy.give_way(lambda: order.append("libère"))
        order.append("reprise")
    thread.join(5)
    assert order == ["libère", "enquête", "reprise"]
    assert heavy.running(tmp_path) is None


def test_passages_not_read_again_stay_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    from synoesis.retrieval.hybrid_search import RetrievedChunk
    from synoesis.retrieval.rerank import OnnxReranker

    def chunk(name: str, score: float) -> RetrievedChunk:
        empty = dict.fromkeys(("ref_date", "published_at", "event_time"))
        return RetrievedChunk(
            name, name, name, name, "", "s", name, "B", "fr", [], score=score, **empty
        )

    reranker = OnnxReranker("m", top=2)
    monkeypatch.setattr(reranker, "scores", lambda query, texts: [-4.0, -2.0])
    ranked = reranker.rerank("q", [chunk("a", 0.9), chunk("b", 0.8), chunk("c", 0.7)])
    assert [c.chunk_id for c in ranked] == ["b", "a", "c"]
    assert ranked[2].score < ranked[1].score

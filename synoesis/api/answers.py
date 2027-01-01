"""The cache around the question service: what is looked up, what is kept, what is dropped."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from sqlalchemy import select

from synoesis.agents.answer_cache import AnswerCache, elements, versions
from synoesis.agents.graph import apply_context
from synoesis.agents.router import route
from synoesis.agents.schemas import AskContext
from synoesis.agents.t2.toolbox import entity_resolver
from synoesis.api.deps import get_qa_service
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import get_redis
from synoesis.core.models import Document

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def answer_cache() -> AnswerCache:
    def embed(question: str) -> list[float]:
        return get_qa_service().agent.retriever.embedder.embed([question])[0]

    return AnswerCache(get_redis(get_settings().redis_url), embed=embed)


class _Actors:
    """The names of the entities, read at most every ten minutes: they are 3 000."""

    def __init__(self, resolve: Callable[[str], list[str]]) -> None:
        self.resolve = resolve
        self.kept: dict[str, tuple[float, list[str]]] = {}
        self.lock = threading.Lock()

    def __call__(self, question: str) -> list[str]:
        with self.lock:
            found = self.kept.get(question)
            if found and time.monotonic() - found[0] < 600:
                return found[1]
        actors = self.resolve(question)
        with self.lock:
            if len(self.kept) > 500:
                self.kept.clear()
            self.kept[question] = (time.monotonic(), actors)
        return actors


actors_of = _Actors(entity_resolver(lambda: session_scope(readonly=True), 12))


class Asked:
    """One question and its place in the cache. A cache that fails is only a miss."""

    def __init__(self, question: str, probation: bool, context: AskContext | None) -> None:
        self.question = question.strip()
        self.since = time.time()  # the evidence is read after this moment
        self.found: dict[str, Any] | None = None
        if context and (context.focus or context.entity_name):
            return  # borrowed from a conversation: it belongs to that conversation
        try:
            decision = route(self.question, include_probation=probation)
            _, decision = apply_context(self.question, decision, context)
            actors = actors_of(self.question)
            self.found = elements(self.question, decision, actors, versions(get_settings()))
        except Exception as exc:
            log.warning("answer cache not used: %s", type(exc).__name__)

    def lookup(self) -> dict[str, Any] | None:
        if self.found is None:
            return None
        started = time.monotonic()
        try:
            hit = answer_cache().lookup(self.question, self.found)
        except Exception as exc:
            log.warning("answer cache not read: %s", type(exc).__name__)
            return None
        if hit is None:
            return None
        served = round((time.monotonic() - started) * 1000)
        nothing = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "model": None}
        return {**hit, "question": self.question, "latency_ms": served, "usage": nothing}

    def store(self, response: dict[str, Any]) -> None:
        if self.found is None:
            return
        try:
            answer_cache().store(
                self.question, self.found, response, _channels(response), self.since
            )
        except Exception as exc:
            log.warning("answer not kept: %s", type(exc).__name__)

    def forget(self) -> None:
        if self.found is not None:
            answer_cache().forget(self.question, self.found)


def _channels(response: dict[str, Any]) -> list[str]:
    ids = [uuid.UUID(s["document_id"]) for s in response.get("sources") or []]
    with session_scope(readonly=True) as session:
        query = select(Document.channel).where(Document.id.in_(ids)).distinct()
        return list(session.scalars(query))

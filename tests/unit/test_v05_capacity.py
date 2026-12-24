"""LLM capacity: routing, quotas, refusals, consent to notify, backups."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from synoesis.alerts.ntfy import send
from synoesis.core.config import Settings
from synoesis.enrich.pipeline import refused_by_provider
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import LangChainProvider, QuotaExhausted, build_provider
from synoesis.llm.quota import MemoryStateStore, QuotaBook, llm_priority
from synoesis.llm.simulate import Flow, simulate_day

HEADERS = {"x-ratelimit-limit-requests": "100", "x-ratelimit-remaining-requests": "20"}


class Out(BaseModel):
    ok: bool


class Refused(Exception):
    status_code = 429
    response = httpx.Response(429, headers={"retry-after": "120"})


class Chat:
    def __init__(self, model: str, log: list[str], refusing: set[str]) -> None:
        self.model, self.log, self.refusing = model, log, refusing

    def with_structured_output(self, *_: Any, **__: Any) -> Chat:
        return self

    def invoke(self, _: Any) -> dict[str, Any]:
        self.log.append(self.model)
        if self.model in self.refusing:
            raise Refused("rate limit reached (429)")
        return {"raw": SimpleNamespace(usage_metadata={}), "parsed": Out(ok=True)}


def provider(refusing: set[str], book: QuotaBook) -> tuple[LangChainProvider, list[str]]:
    log: list[str] = []
    return (
        LangChainProvider(
            "groq",
            {"light": "small", "large": "big"},
            lambda model, _: Chat(model, log, refusing),  # type: ignore[arg-type,return-value]
            routes={"claims": ["small", "alt"]},
            quota=book,
        ),
        log,
    )


def ask(p: LangChainProvider) -> Any:
    return p.generate("s", "u", Out, "light", Budget(1000, 1, 10), "claims")


def test_429_pauses_the_model_until_reset_then_resumes() -> None:
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    book = QuotaBook("groq", MemoryStateStore(), {}, now=lambda: now[0])
    refusing = {"small", "alt"}
    p, log = provider(refusing, book)
    with pytest.raises(QuotaExhausted) as refused:
        ask(p)
    assert log == ["small", "alt"]
    assert refused.value.retry_at == now[0] + timedelta(seconds=120)
    with pytest.raises(QuotaExhausted):
        ask(p)
    assert log == ["small", "alt"], "a paused model is not called again"
    now[0] += timedelta(seconds=121)
    refusing.clear()
    assert ask(p).model == "small"


def test_a_model_that_cannot_produce_the_schema_leaves_its_place() -> None:
    class BadRequestError(Exception):
        status_code = 400

    p, log = provider(set(), QuotaBook("groq", MemoryStateStore(), {}))
    answering = p.factory

    def factory(model: str, seconds: float) -> Any:
        chat = answering(model, seconds)
        if model == "small":

            def refuse(_: Any) -> dict[str, Any]:
                raise BadRequestError("json_validate_failed")

            chat.invoke = refuse  # type: ignore[method-assign]
        return chat

    p.factory = factory
    assert ask(p).model == "alt"
    assert log == ["alt"]


def test_background_work_leaves_the_reserve_to_the_analyst() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    book = QuotaBook("groq", MemoryStateStore(), {4: 0.35}, now=lambda: now)
    book.observe("small", HEADERS)
    book.observe("alt", HEADERS)
    p, log = provider(set(), book)
    token = llm_priority.set(4)
    try:
        with pytest.raises(QuotaExhausted):
            ask(p)
    finally:
        llm_priority.reset(token)
    assert log == []
    assert ask(p).model == "small"


def test_a_typical_day_fits_the_measured_quotas(settings: Settings) -> None:
    day = simulate_day(settings, Flow(backlog=0))
    assert day["fits"], day
    assert max(day["calls_by_model"].values()) <= 200  # full bucket + a day of refill
    catching_up = simulate_day(settings, Flow())
    assert catching_up["urgent_served"], catching_up
    assert catching_up["longest_wait_minutes"]["qa"] <= 5
    assert catching_up["backlog_documents_read"] > 0


def test_old_groq_refusals_do_not_count_as_read() -> None:
    assert refused_by_provider({"rejected": "groq: rate_limited"})
    assert not refused_by_provider({"rejected": "too_short"})


def test_backup_providers_are_silent_without_key(settings: Settings) -> None:
    keyed = settings.model_copy(update={"llm_provider": "groq", "env": "development"})
    keyed.groq_api_key = type(settings.groq_api_key)("k")
    assert build_provider(keyed).name == "groq"
    keyed.cerebras_api_key = type(settings.groq_api_key)("k")
    assert build_provider(keyed).name == "groq+cerebras"


def test_nothing_is_sent_without_explicit_consent(settings: Settings) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings.ntfy_topic = type(settings.ntfy_topic)("topic")
    assert not send(settings, "t", "b", "critical", "http://x", client=client)
    settings.ntfy_enabled = True
    assert send(settings, "t", "b", "critical", "http://x", client=client)
    assert len(calls) == 1


def test_rotation_only_removes_automatic_dumps(tmp_path: Path) -> None:
    from synoesis.maintenance import rotate

    manual = tmp_path / "synoesis-20260101-before.dump"
    manual.touch()
    for day in range(1, 6):
        (tmp_path / f"synoesis-auto-2026010{day}-000000.dump").touch()
    assert len(rotate(tmp_path, 2)) == 3
    assert manual.exists()
    assert len(list(tmp_path.glob("synoesis-auto-*"))) == 2

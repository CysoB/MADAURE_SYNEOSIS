"""Server-Sent Events: streamed QA and the live feed of new events and documents."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from synoesis.agents.answer_cache import AnswerCache
from synoesis.agents.schemas import AskContext, QAResponse
from synoesis.api.audit import record_answer
from synoesis.api.deps import get_qa_service
from synoesis.api.qa_session import close_turn, open_turn
from synoesis.api.routes.ask import persist_trace
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import get_redis
from synoesis.core.models import Document, Event

router = APIRouter(tags=["stream"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
LIVE_POLL_S = 5.0
LIVE_HEARTBEAT_S = 20.0


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


class AskStreamRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    include_probation: bool = False
    context: AskContext | None = None
    regenerate: bool = False
    session_id: str | None = Field(default=None, max_length=64)
    user_id: str = Field(default="local", max_length=64)


def _stamp() -> str:
    with session_scope(readonly=True) as session:
        latest = session.scalar(select(func.max(Event.updated_at)))
    return latest.isoformat() if latest else ""


def _cache() -> AnswerCache:
    settings = get_settings()

    def embed(question: str) -> list[float]:
        return get_qa_service().agent.retriever.embedder.embed([question])[0]

    rerank = None
    if settings.rerank_enabled:  # the light model scores passages, not equal questions

        def rerank(left: str, right: str) -> bool:
            from synoesis.retrieval.rerank import CrossEncoderReranker

            model = CrossEncoderReranker(settings.rerank_model)
            score = float(model._model.predict([(left, right)])[0])
            return score >= 0.5

    return AnswerCache(get_redis(settings.redis_url), embed=embed, rerank=rerank)


def _cache_lookup(request: AskStreamRequest) -> dict[str, Any] | None:
    try:
        context = request.context.model_dump(mode="json") if request.context else None
        hit = _cache().lookup(request.question, context, _stamp())
    except Exception:
        return None
    if not hit:
        return None
    response = dict(hit.get("response") or {})
    response["cache"] = hit.get("cache")
    return response


def _cache_store(request: AskStreamRequest, response: dict[str, Any]) -> None:
    try:
        context = request.context.model_dump(mode="json") if request.context else None
        _cache().store(request.question, context, response, _stamp())
    except Exception:
        return


@router.post("/ask/cache/reject")
def reject_cached(request: AskStreamRequest) -> dict[str, str]:
    _cache().reject(request.question, request.question)
    return {"status": "invalidated"}


@router.get("/ask/cache/metrics")
def cache_metrics() -> dict[str, int]:
    return _cache().metrics()


def ask_events(request: AskStreamRequest) -> Iterator[str]:
    """Message order: meta, token*, (error), result, done."""
    service = get_qa_service()
    stamp = _stamp()
    context, early, resolution = open_turn(
        request.question, request.context, request.session_id, request.user_id, stamp
    )
    if early is not None:
        yield sse(
            "meta",
            {"tier": early.tier.value, "intent": None, "trace_id": None, "memory": "clarify"},
        )
        yield sse("result", {"response": early.model_dump(mode="json")})
        yield sse("done", {})
        return
    request = request.model_copy(update={"context": context})
    cached = None if request.regenerate else _cache_lookup(request)
    if cached is not None:
        record_answer(request.question, QAResponse.model_validate(cached), cached=True)
        close_turn(
            request.question,
            QAResponse.model_validate(cached),
            request.session_id,
            request.user_id,
            resolution,
            stamp,
        )
        yield sse(
            "meta",
            {
                "tier": cached.get("tier"),
                "intent": cached.get("intent"),
                "trace_id": cached.get("trace_id"),
                "cache": cached.get("cache"),
                "memory": resolution.relation if resolution else None,
                "stale": bool(resolution and resolution.stale),
            },
        )
        yield sse("result", {"response": cached})
        yield sse("done", {})
        return
    for message in service.ask_stream(request.question, request.include_probation, request.context):
        if message["type"] == "result":
            _cache_store(request, message["response"])
            close_turn(
                request.question,
                QAResponse.model_validate(message["response"]),
                request.session_id,
                request.user_id,
                resolution,
                stamp,
            )
        if message["type"] == "result":
            persist_trace(
                request.question,
                QAResponse.model_validate(message["response"]),
                {"include_probation": request.include_probation, "streamed": True},
            )
        if message["type"] == "meta" and resolution is not None:
            message = {**message, "memory": resolution.relation, "stale": resolution.stale}
        yield sse(message["type"], message)


@router.post(
    "/ask/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
def ask_stream(request: AskStreamRequest) -> StreamingResponse:
    return StreamingResponse(
        ask_events(request), media_type="text/event-stream", headers=SSE_HEADERS
    )


def _live_batch(since: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with session_scope(readonly=True) as session:
        events = session.execute(
            select(
                Event.id,
                Event.title,
                Event.category,
                Event.confirmation_level,
                Event.country_code,
                Event.updated_at,
            )
            .where(Event.updated_at > since)
            .order_by(Event.updated_at)
            .limit(100)
        ).all()
        documents = session.execute(
            select(
                Document.id,
                Document.title,
                Document.source_id,
                Document.url,
                Document.published_at,
                Document.collected_at,
            )
            .where(Document.collected_at > since, Document.duplicate_of.is_(None))
            .order_by(Document.collected_at)
            .limit(100)
        ).all()
    return [dict(r._mapping) for r in events], [dict(r._mapping) for r in documents]


async def live_events(request: Request, since: datetime) -> AsyncIterator[str]:
    last_beat = asyncio.get_running_loop().time()
    while not await request.is_disconnected():
        events, documents = await asyncio.to_thread(_live_batch, since)
        for row in events:
            yield sse("event", row)
        for row in documents:
            yield sse("document", row)
        stamps = [r["updated_at"] for r in events] + [r["collected_at"] for r in documents]
        if stamps:
            since = max(since, *stamps)
        now = asyncio.get_running_loop().time()
        if now - last_beat > LIVE_HEARTBEAT_S:
            yield ": heartbeat\n\n"
            last_beat = now
        await asyncio.sleep(LIVE_POLL_S)


@router.get(
    "/stream/live",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stream_live(request: Request, since: datetime | None = None) -> StreamingResponse:
    start = since or datetime.now(UTC) - timedelta(minutes=10)
    return StreamingResponse(
        live_events(request, start), media_type="text/event-stream", headers=SSE_HEADERS
    )

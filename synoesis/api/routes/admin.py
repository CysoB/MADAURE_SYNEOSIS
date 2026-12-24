"""Administration: LLM usage (tokens per day, latency, client TTFT, 429s) and recent traces."""

from __future__ import annotations

import json
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Float, cast, func, select
from sqlalchemy.orm import InstrumentedAttribute

from synoesis.api.schemas import LLMUsageAgent, LLMUsageDay, LLMUsageOut, TraceSpan
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, EvalRun, LLMUsage
from synoesis.core.telemetry import TRACE_FILE
from synoesis.eval.store import compare
from synoesis.llm.usage import tokens_used_today

router = APIRouter(prefix="/admin", tags=["admin"])


def _pct(column: ColumnElement[Any] | InstrumentedAttribute[Any], q: float) -> ColumnElement[float]:
    return func.percentile_cont(q).within_group(column)


@router.get("/llm-usage")
def llm_usage(days: int = Query(14, ge=1, le=90)) -> LLMUsageOut:
    since = datetime.now(UTC) - timedelta(days=days)
    day = func.to_char(func.date_trunc("day", LLMUsage.at), "YYYY-MM-DD").label("day")
    query = (
        select(
            day,
            LLMUsage.model,
            LLMUsage.purpose,
            func.count(),
            func.coalesce(func.sum(LLMUsage.input_tokens), 0),
            func.coalesce(func.sum(LLMUsage.output_tokens), 0),
            func.count().filter(LLMUsage.status == "rate_limited"),
            func.count().filter(LLMUsage.status == "error"),
            _pct(LLMUsage.latency_ms, 0.5),
            _pct(LLMUsage.latency_ms, 0.95),
            _pct(LLMUsage.ttft_ms, 0.5),
        )
        .where(LLMUsage.at >= since)
        .group_by(day, LLMUsage.model, LLMUsage.purpose)
        .order_by(day.desc())
    )
    client_ttft = _pct(cast(AuditLog.details["ttft_ms"].astext, Float), 0.5)
    with session_scope(readonly=True) as session:
        rows = session.execute(query).all()
        used = tokens_used_today(session)
        ttft = session.scalar(
            select(client_ttft).where(AuditLog.action == "qa.client_timing", AuditLog.at >= since)
        )
    by_agent: dict[str, list[int]] = {}
    for row in rows:
        bucket = by_agent.setdefault(row[2], [0, 0, 0])
        bucket[0] += int(row[3])
        bucket[1] += int(row[4])
        bucket[2] += int(row[5])
    return LLMUsageOut(
        daily_budget=get_settings().llm_daily_token_budget,
        used_today=used,
        rate_limited_7d=sum(
            r[6] for r in rows if r[0] >= (datetime.now(UTC) - timedelta(days=7)).strftime("%F")
        ),
        client_ttft_p50_ms=ttft,
        by_agent=[
            LLMUsageAgent(
                purpose=purpose, calls=vals[0], input_tokens=vals[1], output_tokens=vals[2]
            )
            for purpose, vals in sorted(by_agent.items())
        ],
        days=[
            LLMUsageDay(
                day=r[0],
                model=r[1],
                purpose=r[2],
                calls=r[3],
                input_tokens=r[4],
                output_tokens=r[5],
                rate_limited=r[6],
                errors=r[7],
                latency_p50_ms=r[8],
                latency_p95_ms=r[9],
                ttft_p50_ms=r[10],
            )
            for r in rows
        ],
    )


class ClientTiming(BaseModel):
    """Time to first token measured in the browser (network and rendering included)."""

    trace_id: str | None = Field(default=None, max_length=64)
    ttft_ms: float = Field(ge=0, le=600_000)
    total_ms: float = Field(ge=0, le=600_000)


@router.post("/client-timing", status_code=204)
def client_timing(timing: ClientTiming) -> None:
    with session_scope() as session:
        session.add(
            AuditLog(
                actor="ui",
                action="qa.client_timing",
                target="ask.stream",
                details={"ttft_ms": timing.ttft_ms, "total_ms": timing.total_ms},
                trace_id=timing.trace_id,
            )
        )


@router.get("/traces")
def recent_traces(
    limit: int = Query(200, ge=1, le=2000), name: str | None = Query(None, max_length=100)
) -> list[TraceSpan]:
    """Most recent spans from the local JSONL exporter (when Langfuse is not running)."""
    path = get_settings().traces_dir / TRACE_FILE
    if not path.exists():
        return []
    tail: deque[str] = deque(maxlen=limit * 5 if name else limit)
    with path.open(encoding="utf-8") as handle:
        tail.extend(handle)
    spans = []
    for line in reversed(tail):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if name and not str(record.get("name", "")).startswith(name):
            continue
        spans.append(TraceSpan.model_validate(record))
        if len(spans) >= limit:
            break
    return spans


class EvalRunOut(BaseModel):
    id: str
    tag: str
    suite: str
    metrics: dict[str, Any]
    items: int
    model: str | None
    prompt_version: str | None
    at: datetime


class EvalDelta(BaseModel):
    suite: str
    metric: str
    before: float | None
    after: float | None
    higher_is_better: bool
    regression: bool | None = Field(description="null when one side was not measured")


class EvalComparison(BaseModel):
    tags: list[str] = Field(description="Most recent first")
    tag: str | None
    reference: str | None
    rows: list[EvalDelta]


@router.get("/eval/runs")
def eval_runs(
    tag: str | None = Query(None, max_length=64),
    suite: str | None = Query(None, max_length=32),
    limit: int = Query(50, ge=1, le=500),
) -> list[EvalRunOut]:
    """Runs of the evaluation bench, most recent first."""
    query = select(EvalRun).order_by(EvalRun.at.desc()).limit(limit)
    if tag:
        query = query.where(EvalRun.tag == tag)
    if suite:
        query = query.where(EvalRun.suite == suite)
    with session_scope(readonly=True) as session:
        return [
            EvalRunOut(
                id=str(r.id),
                tag=r.tag,
                suite=r.suite,
                metrics=r.metrics,
                items=r.items,
                model=r.model,
                prompt_version=r.prompt_version,
                at=r.at,
            )
            for r in session.scalars(query)
        ]


@router.get("/eval/comparison")
def eval_comparison(
    tag: str | None = Query(None, max_length=64), reference: str | None = Query(None, max_length=64)
) -> EvalComparison:
    """Latest version against the one before it that measured the most of the same suites."""
    with session_scope(readonly=True) as session:
        last = func.max(EvalRun.at)
        rows = session.execute(
            select(EvalRun.tag, func.array_agg(EvalRun.suite.distinct()))
            .group_by(EvalRun.tag)
            .order_by(last.desc())
        ).all()
        suites = {name: set(found) for name, found in rows}
        tags = list(suites)
        tag = tag or (tags[0] if tags else None)
        if tag and reference is None:
            older = [t for t in (tags[tags.index(tag) + 1 :] if tag in tags else []) if suites[t] & suites[tag]]
            reference = max(older, key=lambda t: len(suites[t] & suites[tag]), default=None)
        deltas = compare(session, tag, reference) if tag and reference else []
    return EvalComparison(
        tags=tags, tag=tag, reference=reference, rows=[EvalDelta(**d) for d in deltas]
    )

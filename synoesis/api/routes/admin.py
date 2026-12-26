"""Administration: LLM usage (tokens per day, latency, client TTFT, 429s) and recent traces."""

from __future__ import annotations

import json
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Float, cast, func, select
from sqlalchemy.orm import InstrumentedAttribute

from synoesis.api.schemas import LLMUsageAgent, LLMUsageDay, LLMUsageOut, TraceSpan
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import (
    AuditLog,
    ClassifierVersion,
    EvalRun,
    Event,
    EventLabel,
    LLMModelState,
    LLMUsage,
    Source,
)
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


class ModelCapacity(BaseModel):
    provider: str
    model: str
    available: bool
    limit_requests: int | None = Field(description="Requests a day; null until a first response")
    requests_left: int | None = Field(description="Estimate, with what was earned back since")
    limit_tokens: int | None
    paused_until: datetime | None
    last_error: str | None
    observed_at: datetime | None
    calls_24h: int
    tokens_24h: int
    refused_24h: int
    purposes: list[str] = Field(description="Tasks routed to this model, first choice first")


class QueueLine(BaseModel):
    kind: str
    priority: int
    pending: int
    running: int
    done: int
    failed: int
    done_24h: int
    next_try_at: datetime | None
    last_error: str | None


class CapacityOut(BaseModel):
    models: list[ModelCapacity]
    queue: list[QueueLine]
    reserves: dict[int, float] = Field(description="Share of the day kept for more urgent work")
    backlog_total: int
    backlog_done: int
    backups: list[str] = Field(description="Providers whose key is set")
    disabled_backups: dict[str, str] = Field(description="Provider -> variable to fill")


@router.get("/llm-capacity")
def llm_capacity() -> CapacityOut:
    """Quota of each model as its own responses reported it, and the queue waiting for it."""
    from synoesis.enrich.backlog import progress
    from synoesis.llm.provider import BACKUPS
    from synoesis.llm.queue import queue_state
    from synoesis.llm.quota import ModelState

    settings, now = get_settings(), datetime.now(UTC)
    routes = settings.routes()
    with session_scope(readonly=True) as session:
        states = session.scalars(select(LLMModelState).order_by(LLMModelState.model)).all()
        used = {
            model: (calls, tokens, refused)
            for model, calls, tokens, refused in session.execute(
                select(
                    LLMUsage.model,
                    func.count().filter(LLMUsage.status != "rate_limited"),
                    func.coalesce(func.sum(LLMUsage.input_tokens + LLMUsage.output_tokens), 0),
                    func.count().filter(LLMUsage.status == "rate_limited"),
                )
                .where(LLMUsage.at >= now - timedelta(hours=24))
                .group_by(LLMUsage.model)
            )
        }
        models = []
        for row in states:
            state = ModelState(**{f: getattr(row, f) for f in ModelState.__dataclass_fields__})
            calls, tokens, refused = used.get(row.model, (0, 0, 0))
            models.append(
                ModelCapacity(
                    provider=row.provider,
                    model=row.model,
                    available=row.available,
                    limit_requests=row.limit_requests,
                    requests_left=state.requests_left(now),
                    limit_tokens=row.limit_tokens,
                    paused_until=row.paused_until
                    if row.paused_until and row.paused_until > now
                    else None,
                    last_error=row.last_error,
                    observed_at=row.observed_at,
                    calls_24h=calls,
                    tokens_24h=tokens,
                    refused_24h=refused,
                    purposes=sorted(
                        (p for p, r in routes.items() if row.model in r),
                        key=lambda p: (routes[p].index(row.model), p),
                    ),
                )
            )
        queue = [QueueLine(**line) for line in queue_state(session)]
        backlog = progress(session)
    keyed = {n: bool(getattr(settings, f"{n}_api_key").get_secret_value()) for n in BACKUPS}
    return CapacityOut(
        models=models,
        queue=queue,
        reserves=settings.llm_reserves,
        backlog_total=backlog["total"],
        backlog_done=backlog["done"],
        backups=[n for n, ok in keyed.items() if ok],
        disabled_backups={n: f"{n.upper()}_API_KEY" for n, ok in keyed.items() if not ok},
    )


class ClassifierOut(BaseModel):
    version: str | None
    trained_at: datetime | None
    metrics: dict[str, Any]
    labels_by_source: dict[str, int]
    events: int
    other_events: int
    validated_events: int
    uncertain_events: int
    by_model: dict[str, int]


@router.get("/classifier")
def classifier_state() -> ClassifierOut:
    with session_scope(readonly=True) as session:
        active = session.scalar(select(ClassifierVersion).where(ClassifierVersion.active.is_(True)))
        labels = session.execute(
            select(EventLabel.label_source, func.count()).group_by(EventLabel.label_source)
        ).tuples()
        total, other, validated, uncertain = session.execute(
            select(
                func.count(),
                func.count().filter(Event.category == "other"),
                func.count().filter(Event.category_status == "validated"),
                func.count().filter(Event.category_status == "uncertain"),
            )
        ).one()
        models = session.execute(
            select(func.coalesce(Event.category_model, "inconnu"), func.count()).group_by(
                Event.category_model
            )
        ).tuples()
        return ClassifierOut(
            version=active.version if active else None,
            trained_at=active.created_at if active else None,
            metrics=active.metrics if active else {},
            labels_by_source=dict(labels.all()),
            events=total,
            other_events=other,
            validated_events=validated,
            uncertain_events=uncertain,
            by_model=dict(models.all()),
        )


class DisabledConnector(BaseModel):
    id: str
    name: str
    kind: str
    variable: str | None
    keyless_mode: str | None = Field(description="What still works without the key")


class LocalModelOut(BaseModel):
    name: str
    use: str
    licence: str
    memory_mb: int | None = Field(description="Null when it was not measured alone")
    note: str


@router.get("/models")
def local_models() -> list[LocalModelOut]:
    """Local models in use, their licence and the memory they add."""
    from dataclasses import asdict

    from synoesis.core.model_registry import MODELS

    return [LocalModelOut(**asdict(m)) for m in MODELS]


@router.get("/connectors/disabled")
def disabled_connectors() -> list[DisabledConnector]:
    """Sources waiting for a key: the name of the variable, never its value."""
    from synoesis.ingest.core.registry import RegistryError
    from synoesis.ingest.core.runner import config_from_row
    from synoesis.ingest.core.sheet import KEYLESS_KINDS, blocked_reason, secret_value

    settings = get_settings()
    out = []
    with session_scope(readonly=True) as session:
        for row in session.scalars(select(Source).order_by(Source.id)):
            try:
                cfg = config_from_row(row)
            except (ValueError, RegistryError):
                continue
            if not cfg.secret_ref or secret_value(cfg, settings):
                continue
            blocked = blocked_reason(cfg, settings) == "disabled_missing_credentials"
            if blocked or cfg.kind in KEYLESS_KINDS:
                out.append(
                    DisabledConnector(
                        id=row.id,
                        name=row.name,
                        kind=row.kind,
                        variable=cfg.secret_ref,
                        keyless_mode=None if blocked else "données publiques sans clé",
                    )
                )
    return out


class EnvVariable(BaseModel):
    name: str
    state: Literal["présente", "absente", "invalide"]
    use: str
    where: str
    limits: str
    detail: str
    tested: bool


class EnvCheck(BaseModel):
    at: datetime | None = Field(description="Null: never checked")
    variables: list[EnvVariable]


@router.get("/env-check")
def env_check() -> EnvCheck:
    """Last check of the variables: their state, never a value."""
    from synoesis.envcheck import RESULTS

    if not RESULTS.exists():
        return EnvCheck(at=None, variables=[])
    return EnvCheck.model_validate_json(RESULTS.read_text(encoding="utf-8"))


@router.post("/env-check")
def run_env_check() -> EnvCheck:
    """One small call per key that is present."""
    from synoesis.envcheck import RESULTS, run

    run(get_settings())
    return EnvCheck.model_validate_json(RESULTS.read_text(encoding="utf-8"))


class Consent(BaseModel):
    allowed: bool


@router.get("/llm-consent")
def llm_consent() -> Consent:
    """May the questions and notes of the analyst go to the backup model services?"""
    from synoesis.llm.consent import allowed

    return Consent(allowed=allowed())


@router.post("/llm-consent")
def set_llm_consent(body: Consent) -> Consent:
    from synoesis.llm.consent import allow

    with session_scope() as session:
        allow(session, body.allowed)
    return body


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


# Measures of the product kept in the same table, not runs of the bench.
NOT_BENCH = ("monthly-forecast", "media-map")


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
    query = (
        select(EvalRun)
        .where(EvalRun.suite.not_in(NOT_BENCH))
        .order_by(EvalRun.at.desc())
        .limit(limit)
    )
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
            .where(EvalRun.suite.not_in(NOT_BENCH))
            .group_by(EvalRun.tag)
            .order_by(last.desc())
        ).all()
        suites = {name: set(found) for name, found in rows}
        tags = list(suites)
        tag = tag or (tags[0] if tags else None)
        if tag and reference is None:
            older = [
                t
                for t in (tags[tags.index(tag) + 1 :] if tag in tags else [])
                if suites[t] & suites[tag]
            ]
            reference = max(older, key=lambda t: len(suites[t] & suites[tag]), default=None)
        deltas = compare(session, tag, reference) if tag and reference else []
    return EvalComparison(
        tags=tags, tag=tag, reference=reference, rows=[EvalDelta(**d) for d in deltas]
    )

"""Runs T2 investigations in the background and persists every step (replayable).

The agents only read the database; persistence of the investigation itself is done here, on
the API side, with the write role."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from synoesis.agents.rating import CONFIDENCE_VERSION
from synoesis.agents.router import Route
from synoesis.agents.schemas import Intent, Tier
from synoesis.agents.t2.investigation import InvestigationDeps, Investigator, QuotaPause
from synoesis.agents.t2.plan import PlanLimits
from synoesis.agents.t2.toolbox import DbToolbox, entity_resolver
from synoesis.agents.verification import Verifier, llm_group_judge
from synoesis.api.audit import record
from synoesis.api.deps import build_verifier, get_qa_service, source_reliability
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.core.heavy import heavy_task
from synoesis.core.models import Investigation
from synoesis.llm.budgets import Budget
from synoesis.llm.capacity import investigation_wait
from synoesis.llm.provider import ModelTier
from synoesis.retrieval.hybrid_search import SearchFilters

log = logging.getLogger(__name__)
_lock = threading.Lock()
_active: set[uuid.UUID] = set()
MAX_RESUMES = 6  # an investigation that keeps failing ends with what it has
POLL_S = 10.0


QUOTA_REASON = "quota des modèles insuffisant"
BUSY_REASON = "une autre enquête est en cours"
RESTART_REASON = "reprise après un arrêt du serveur"


def build_deps(
    settings: Settings, prospective: bool, flow: str = "investigation"
) -> InvestigationDeps:
    qa = get_qa_service()
    provider = qa.agent.provider
    readonly = lambda: session_scope(readonly=True)  # noqa: E731
    tier: ModelTier = "large" if settings.verifier_model_tier == "heavy" else "light"

    def verifier(budget: Budget) -> Verifier:
        return build_verifier(settings, None, llm_group_judge(provider, tier, budget))

    return InvestigationDeps(
        provider=provider,
        toolbox=DbToolbox(qa.agent, readonly),
        verifier=verifier,
        hmac_key=settings.agent_hmac_key.get_secret_value().encode(),
        limits=PlanLimits(
            max_steps=settings.t2_max_workers,
            max_tokens=settings.t2_max_tokens,
            max_calls=settings.t2_max_calls,
            worker_max_tokens=settings.t2_worker_max_tokens,
            prospective=prospective,
        ),
        max_seconds=settings.t2_max_seconds,
        max_calls=settings.t2_max_calls,
        resolve_entities=entity_resolver(readonly),
        reliability=source_reliability,
        quota_wait=lambda: investigation_wait(settings, share=0.2),
        flow=flow,
    )


def _append_step(investigation_id: uuid.UUID, kind: str, data: dict[str, Any]) -> None:
    step = {"kind": kind, "at": datetime.now(UTC).isoformat(), "data": data}
    with session_scope() as session:
        session.execute(
            text("UPDATE investigations SET steps = steps || CAST(:step AS jsonb) WHERE id = :id"),
            {"step": json.dumps([step], ensure_ascii=False, default=str), "id": investigation_id},
        )


def _save_checkpoint(investigation_id: uuid.UUID, checkpoint: dict[str, Any]) -> None:
    with session_scope() as session:
        session.execute(
            update(Investigation)
            .where(Investigation.id == investigation_id)
            .values(checkpoint=checkpoint)
        )


def _set(investigation_id: uuid.UUID, **values: Any) -> None:
    with session_scope() as session:
        session.execute(
            update(Investigation).where(Investigation.id == investigation_id).values(**values)
        )


def queue_position(session: Session, row: Investigation) -> int | None:
    """1 for the next one to run. The running investigation is not in the queue."""
    if row.status != "queued":
        return None
    ahead = session.scalar(
        select(func.count())
        .select_from(Investigation)
        .where(Investigation.status == "queued", Investigation.created_at < row.created_at)
    )
    return int(ahead or 0) + 1


def _run(
    investigation_id: uuid.UUID,
    question: str,
    route: Route,
    checkpoint: dict[str, Any] | None = None,
) -> None:
    def emit(kind: str, data: dict[str, Any]) -> None:
        try:
            _append_step(investigation_id, kind, data)
        except Exception:  # a lost step must not kill the investigation
            log.exception("could not persist step %s", kind)

    def waits(reason: str) -> None:
        _set(investigation_id, status="queued", queue_reason=reason, not_before=None)
        emit("queued", {"reason": reason})

    values: dict[str, Any]
    place = heavy_task(
        "enquête", urgent=True, on_wait=waits,
        min_available_mb=get_settings().heavy_need("investigation"),
    )  # fmt: skip
    try:
        place.__enter__()
    except Exception:
        log.exception("investigation %s could not take the place", investigation_id)
        with _lock:
            _active.discard(investigation_id)
        return
    _set(investigation_id, status="running", queue_reason=None)
    try:
        deps = build_deps(get_settings(), route.intent == Intent.FORECAST, route.flow)
        resumes = int((checkpoint or {}).get("resumes", 0))
        base = {**(checkpoint or {}), "resumes": resumes}
        if resumes >= MAX_RESUMES:
            deps.quota_wait = lambda: None
        result = Investigator(
            deps, emit, base, lambda done: _save_checkpoint(investigation_id, done)
        ).run(question, route.filters)
        values = {
            "status": "partial" if result.partial else "done",
            "plan": result.plan,
            "plan_sha256": result.plan_sha256,
            "result": result.model_dump(mode="json", exclude={"assessment", "ach"}),
            "assessment": result.assessment.model_dump(mode="json") if result.assessment else None,
            "ach": result.ach.model_dump(mode="json") if result.ach else None,
            "faithfulness": result.faithfulness,
            "partial": result.partial,
            "tokens": result.tokens,
            "checkpoint": None,
            "confidence_version": CONFIDENCE_VERSION,
            "finished_at": datetime.now(UTC),
        }
        record(
            question,
            {
                "tier": route.tier.value,
                "reason": route.reason,
                "flow": route.flow,
                "investigation": str(investigation_id),
            },
            {"answer": result.answer, "partial": result.partial},
            [e.id for e in result.evidence],
            [
                {"claim": c.text, "verdict": c.verdict, "status": c.epistemic_status}
                for c in [*result.claims, *result.removed_claims]
            ],
            plan_sha256=result.plan_sha256,
        )
    except QuotaPause as exc:
        emit("queued", {"not_before": exc.until.isoformat(), "reason": QUOTA_REASON})
        values = {"status": "queued", "not_before": exc.until, "queue_reason": QUOTA_REASON}
    except Exception as exc:
        log.exception("investigation %s failed", investigation_id)
        emit("error", {"error": type(exc).__name__})
        values = {
            "status": "error",
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            "finished_at": datetime.now(UTC),
        }
    finally:
        place.__exit__(None, None, None)
        with _lock:
            _active.discard(investigation_id)
    _set(investigation_id, **values)


def start(question: str, route: Route, max_parallel: int = 1) -> uuid.UUID:
    """Create the investigation row, then run it, or queue it until the models can take it."""
    investigation_id = uuid.uuid4()
    until = investigation_wait(get_settings())
    if until is None:
        with _lock:
            if len(_active) < max_parallel:
                _active.add(investigation_id)
            else:
                until = datetime.now(UTC)
        reason = BUSY_REASON
    else:
        reason = QUOTA_REASON
    route_info = {
        "tier": route.tier.value,
        "intent": route.intent.value if route.intent else None,
        "reason": route.reason,
        "flow": route.flow,
        "filters": route.filters.model_dump(mode="json"),
    }
    with session_scope() as session:
        session.add(
            Investigation(
                id=investigation_id,
                question=question,
                status="queued" if until else "running",
                route=route_info,
                steps=[],
                not_before=until,
                queue_reason=reason if until else None,
            )
        )
    _append_step(investigation_id, "route", route_info)
    if until:
        _append_step(
            investigation_id, "queued", {"not_before": until.isoformat(), "reason": reason}
        )
    else:
        _launch(investigation_id, question, route)
    return investigation_id


def _launch(
    investigation_id: uuid.UUID,
    question: str,
    route: Route,
    checkpoint: dict[str, Any] | None = None,
) -> None:
    threading.Thread(
        target=_run,
        args=(investigation_id, question, route, checkpoint),
        daemon=True,
        name=f"t2-{investigation_id}",
    ).start()


def _route_of(row: Investigation) -> Route:
    saved = row.route or {}
    return Route(
        tier=Tier.T2,
        intent=Intent(saved["intent"]) if saved.get("intent") else None,
        filters=SearchFilters.model_validate(saved.get("filters") or {}),
        reason=str(saved.get("reason") or ""),
        flow=saved.get("flow") or "investigation",
    )


def recover() -> int:
    """At start-up, investigations cut by the last stop go back to the queue."""
    with session_scope() as session:
        rows = session.scalars(select(Investigation).where(Investigation.status == "running")).all()
        for row in rows:
            if not is_active(row.id):
                row.status, row.queue_reason = "queued", RESTART_REASON
                row.not_before = datetime.now(UTC)
        return len(rows)


def launch_due(max_parallel: int = 1) -> uuid.UUID | None:
    """Start the oldest queued investigation whose time has come, if the quota allows it."""
    now = datetime.now(UTC)
    with _lock:
        if len(_active) >= max_parallel:
            return None
    with session_scope() as session:
        row = session.scalars(
            select(Investigation)
            .where(
                Investigation.status == "queued",
                or_(Investigation.not_before.is_(None), Investigation.not_before <= now),
            )
            .order_by(Investigation.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if row is None:
            return None
        checkpoint = dict(row.checkpoint or {})
        until = investigation_wait(get_settings(), share=0.4 if checkpoint.get("plan") else 1.0)
        if until and int(checkpoint.get("resumes", 0)) < MAX_RESUMES:
            row.not_before, row.queue_reason = until, QUOTA_REASON
            return None
        checkpoint["resumes"] = int(checkpoint.get("resumes", 0)) + 1
        row.status, row.not_before, row.queue_reason = "running", None, None
        row.checkpoint = checkpoint
        investigation_id, question, route = row.id, row.question, _route_of(row)
        with _lock:
            _active.add(investigation_id)
    _launch(investigation_id, question, route, checkpoint)
    return investigation_id


def dispatcher(stop: threading.Event) -> None:
    """Runs in the API process, the one that executes investigations."""
    try:
        recover()
    except Exception:
        log.exception("queued investigations could not be recovered")
    while not stop.wait(POLL_S):
        try:
            launch_due()
        except Exception:
            log.exception("queued investigations could not be read")


def is_active(investigation_id: uuid.UUID) -> bool:
    with _lock:
        return investigation_id in _active

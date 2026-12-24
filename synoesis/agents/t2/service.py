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

from sqlalchemy import text, update

from synoesis.agents.router import Route
from synoesis.agents.schemas import Intent
from synoesis.agents.t2.investigation import InvestigationDeps, Investigator
from synoesis.agents.t2.plan import PlanLimits
from synoesis.agents.t2.toolbox import DbToolbox, entity_resolver
from synoesis.agents.verification import Verifier, llm_judge
from synoesis.api.audit import record
from synoesis.api.deps import build_verifier, get_qa_service, source_reliability
from synoesis.core.config import Settings, get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import Investigation
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import ModelTier

log = logging.getLogger(__name__)
_lock = threading.Lock()
_active: set[uuid.UUID] = set()


class InvestigationBusyError(RuntimeError):
    pass


def build_deps(settings: Settings, prospective: bool) -> InvestigationDeps:
    qa = get_qa_service()
    provider = qa.agent.provider
    readonly = lambda: session_scope(readonly=True)  # noqa: E731
    tier: ModelTier = "large" if settings.verifier_model_tier == "heavy" else "light"

    def verifier(budget: Budget) -> Verifier:
        return build_verifier(settings, llm_judge(provider, tier, budget))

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
    )


def _append_step(investigation_id: uuid.UUID, kind: str, data: dict[str, Any]) -> None:
    step = {"kind": kind, "at": datetime.now(UTC).isoformat(), "data": data}
    with session_scope() as session:
        session.execute(
            text("UPDATE investigations SET steps = steps || CAST(:step AS jsonb) WHERE id = :id"),
            {"step": json.dumps([step], ensure_ascii=False, default=str), "id": investigation_id},
        )


def _run(investigation_id: uuid.UUID, question: str, route: Route) -> None:
    def emit(kind: str, data: dict[str, Any]) -> None:
        try:
            _append_step(investigation_id, kind, data)
        except Exception:  # a lost step must not kill the investigation
            log.exception("could not persist step %s", kind)

    values: dict[str, Any]
    try:
        deps = build_deps(get_settings(), prospective=route.intent == Intent.FORECAST)
        result = Investigator(deps, emit).run(question, route.filters)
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
        }
        record(
            question,
            {
                "tier": route.tier.value,
                "reason": route.reason,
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
    except Exception as exc:
        log.exception("investigation %s failed", investigation_id)
        emit("error", {"error": type(exc).__name__})
        values = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    finally:
        with _lock:
            _active.discard(investigation_id)
    with session_scope() as session:
        session.execute(
            update(Investigation)
            .where(Investigation.id == investigation_id)
            .values(finished_at=datetime.now(UTC), **values)
        )


def start(question: str, route: Route, max_parallel: int = 1) -> uuid.UUID:
    """Create the investigation row and run it in a background thread."""
    with _lock:
        if len(_active) >= max_parallel:
            raise InvestigationBusyError("an investigation is already running")
        investigation_id = uuid.uuid4()
        _active.add(investigation_id)
    route_info = {
        "tier": route.tier.value,
        "intent": route.intent.value if route.intent else None,
        "reason": route.reason,
        "filters": route.filters.model_dump(mode="json"),
    }
    with session_scope() as session:
        session.add(
            Investigation(
                id=investigation_id, question=question, status="running", route=route_info, steps=[]
            )
        )
    _append_step(investigation_id, "route", route_info)
    threading.Thread(
        target=_run,
        args=(investigation_id, question, route),
        daemon=True,
        name=f"t2-{investigation_id}",
    ).start()
    return investigation_id


def is_active(investigation_id: uuid.UUID) -> bool:
    with _lock:
        return investigation_id in _active

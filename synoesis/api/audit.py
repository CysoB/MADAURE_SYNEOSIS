"""Append-only journal of what the assistant answered. Insert only: no route reads it, the
read-only role has no access and the database refuses UPDATE, DELETE and TRUNCATE."""

from __future__ import annotations

import logging
from typing import Any

from synoesis.agents.schemas import QAResponse
from synoesis.core.db import session_scope
from synoesis.core.models import AnswerAudit

log = logging.getLogger(__name__)


def record(
    question: str,
    route: dict[str, Any],
    output: dict[str, Any],
    chunk_ids: list[str] | None = None,
    verdicts: list[dict[str, Any]] | None = None,
    plan_sha256: str | None = None,
    trace_id: str | None = None,
) -> None:
    """A journal failure is logged and never hides the answer from the analyst."""
    try:
        with session_scope() as session:
            session.add(
                AnswerAudit(
                    question=question,
                    route=route,
                    plan_sha256=plan_sha256,
                    chunk_ids=chunk_ids or [],
                    output=output,
                    verdicts=verdicts or [],
                    trace_id=trace_id,
                )
            )
    except Exception:
        log.exception("answer audit could not be written")


def record_answer(question: str, response: QAResponse, cached: bool = False) -> None:
    record(
        question,
        {
            "tier": response.tier.value,
            "intent": response.intent.value if response.intent else None,
            "filters": response.filters,
            "cached": cached,
        },
        {
            "answer": response.answer,
            "abstained": response.abstained,
            "reason": response.abstention_reason,
        },
        [s.chunk_id for s in response.sources],
        [
            {"claim": c.text, "verdict": c.verdict, "status": c.epistemic_status}
            for c in response.claims
        ]
        + [
            {"claim": c.text, "verdict": "removed", "reason": c.reason}
            for c in response.removed_claims
        ],
        trace_id=response.trace_id,
    )

"""Documents lost by refused model calls before v0.5: put back in the queue, priority 4."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import Document, LLMTask, ProcessingStep, Source
from synoesis.enrich.pipeline import eligible
from synoesis.llm.queue import BACKLOG, enqueue_tasks

ORIGIN = "groq-refusal"
_REFUSED = ProcessingStep.detail["rejected"].astext.like("groq:%")


def enqueue_backlog(session: Session) -> dict[str, int]:
    """The marks stay in place: the extraction itself treats them as "not read yet"
    (`refused_by_provider`) and replaces them. `claims_lookback_days` does not apply. The
    most recent documents of the most reliable sources come first."""
    marked = session.scalar(
        select(func.count())
        .select_from(ProcessingStep)
        .where(ProcessingStep.step == "claims", _REFUSED)
    )
    documents: Any = session.scalars(
        eligible(select(Document))
        .join(
            ProcessingStep,
            (ProcessingStep.document_id == Document.id) & (ProcessingStep.step == "claims"),
        )
        .join(Source, Source.id == Document.source_id)
        .where(_REFUSED)
        .order_by(
            func.coalesce(Document.published_at, Document.collected_at).desc(), Source.reliability
        )
    ).all()
    added = enqueue_tasks(
        session, "claims", [str(d.id) for d in documents], BACKLOG, {"origin": ORIGIN}
    )
    return {"marked": marked or 0, "eligible": len(documents), "queued": added}


def progress(session: Session) -> dict[str, Any]:
    rows = dict(
        session.execute(
            select(LLMTask.status, func.count())
            .where(LLMTask.kind == "claims", LLMTask.payload["origin"].astext == ORIGIN)
            .group_by(LLMTask.status)
        )
        .tuples()
        .all()
    )
    total = sum(rows.values())
    return {"total": total, "done": rows.get("done", 0), "by_status": rows}

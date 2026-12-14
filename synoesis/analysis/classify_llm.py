"""Language-model classification beside the lexical label.

The operational `category` is left unchanged. Each result is stored on `llm_category`
and in the event history. A rerun skips events already marked with this version.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import AnalysisJob, Claim, Event, EventUpdate
from synoesis.llm.budgets import Budget, BudgetExceeded
from synoesis.llm.fake import match_categories
from synoesis.llm.provider import LLMError, build_provider
from synoesis.llm.usage import sql_recorder

VERSION = "llm-taxonomy-v1"
ALLOWED = {
    "political_violence",
    "protest",
    "diplomacy",
    "domestic_politics",
    "defense",
    "economy",
    "energy",
    "technology",
    "cyber",
    "sport",
    "natural_disaster",
    "health",
    "society",
    "other",
}


class Guess(BaseModel):
    category: str = Field(max_length=64)
    reason: str = Field(max_length=240)


def classify_batch(session: Session, settings: Settings, limit: int | None = None) -> dict:
    done = set(
        session.scalars(
            select(EventUpdate.event_id).where(
                EventUpdate.kind == "llm_classified",
                EventUpdate.detail["version"].astext == VERSION,
            )
        )
    )
    pending = [event for event in session.scalars(select(Event).order_by(Event.created_at.asc())) if event.id not in done]
    cap = settings.classify_max_calls if limit is None else limit
    job = AnalysisJob(
        kind="classification",
        status="running",
        processed=0,
        total=len(pending),
        skipped=len(done),
        errors=0,
        detail={"version": VERSION, "cap": cap},
    )
    session.add(job)
    session.flush()
    provider = build_provider(settings, sql_recorder())
    budget = Budget(max_tokens=max(800, cap * 400), max_calls=cap, max_seconds=max(30, cap * 8))
    now = datetime.now(UTC)
    stopped = ""
    for event in pending[:cap]:
        claims = list(session.scalars(select(Claim).where(Claim.event_id == event.id).limit(6)))
        body = "\n".join(
            [event.title or "", event.description or ""] + [claim.text or "" for claim in claims]
        )[:2500]
        try:
            result = provider.generate(
                "Classify the news item into exactly one category from this list: "
                + ", ".join(sorted(ALLOWED))
                + ". Definitions: political_violence is an attack, armed clash or offensive; "
                "protest is a demonstration or strike; diplomacy is talks or agreements between states; "
                "domestic_politics is a government, mayor or party decision inside one country; "
                "defense is military posture without a described attack; economy is markets, prices or regulation; "
                "natural_disaster is an earthquake, flood or storm; sport is a match or bout; "
                "other only if none of these is established by the text. "
                "A factory blast is not political_violence unless the text says it was an attack. "
                "Use only the text. Do not invent facts. Return JSON with category and reason.",
                body,
                Guess,
                "light",
                budget,
                purpose="classify",
            )
        except BudgetExceeded:
            stopped = "quota"
            break
        except LLMError:
            job.errors += 1
            continue
        category = result.output.category.strip()
        if category not in ALLOWED:
            job.errors += 1
            continue
        previous = event.category
        event.llm_category = category
        session.add(
            EventUpdate(
                event_id=event.id,
                at=now,
                kind="llm_classified",
                detail={
                    "version": VERSION,
                    "lexical_category": previous,
                    "llm_category": category,
                    "reason": result.output.reason[:240],
                    "model": result.model,
                    "lexical_hints": match_categories(body),
                },
            )
        )
        job.processed += 1
        session.flush()
    job.status = "stopped" if stopped else "done"
    job.finished_at = datetime.now(UTC)
    job.detail = {**job.detail, "stopped": stopped, "remaining": max(0, len(pending) - job.processed)}
    return {
        "processed": job.processed,
        "skipped": job.skipped,
        "errors": job.errors,
        "remaining": job.detail["remaining"],
        "status": job.status,
    }

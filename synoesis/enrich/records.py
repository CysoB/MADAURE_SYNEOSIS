"""Records of a dataset (UCDP, seismic networks): one record is one event, its category is
the subject of the dataset, and no language model has anything to add to it."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from synoesis.core.models import Claim, Document, Event, Hyperedge, ProcessingStep, Relation, Source

RECORD = "record"  # value of `claims.model` and `events.category_model`
CATEGORY = {
    "ucdp": "political_violence",
    "usgs": "natural_disaster",
    "emsc": "natural_disaster",
    "gdacs": "natural_disaster",
    "eonet": "natural_disaster",
}


def record_category(session: Session, document: Document) -> str | None:
    source = session.get(Source, document.source_id)
    return CATEGORY.get(source.kind) if source else None


def already_recorded(session: Session, claim: Claim, events: list[Event]) -> set[Any]:
    """Events that hold another record of the same dataset: this one is a different event."""
    document = session.get(Document, claim.document_id)
    if document is None or not events or record_category(session, document) is None:
        return set()
    return set(
        session.scalars(
            select(Claim.event_id)
            .join(Document, Document.id == Claim.document_id)
            .where(
                Claim.event_id.in_([e.id for e in events]),
                Document.source_id == document.source_id,
                Document.id != document.id,
            )
        )
    )


def remove_claims(session: Session, rows: Sequence[Claim]) -> tuple[set[Any], set[Any]]:
    """Delete claims, and the events that held nothing else and no analyst decided on.
    Returns (events deleted, events kept)."""
    claims, touched = [c.id for c in rows], {c.event_id for c in rows if c.event_id}
    kept = set(
        session.scalars(
            select(Event.id).where(
                Event.id.in_(touched),
                or_(
                    Event.category_status == "validated",
                    Event.id.in_(
                        select(Claim.event_id).where(
                            Claim.event_id.in_(touched), Claim.id.not_in(claims)
                        )
                    ),
                ),
            )
        )
    )
    gone = touched - kept
    session.execute(delete(Hyperedge).where(Hyperedge.event_id.in_(gone)))
    session.execute(
        delete(Relation).where(
            or_(Relation.src_event_id.in_(gone), Relation.dst_event_id.in_(gone))
        )
    )
    session.execute(delete(Claim).where(Claim.id.in_(claims)))
    session.execute(delete(Event).where(Event.id.in_(gone)))
    return gone, kept


def rebuild_records(session: Session) -> dict[str, int]:
    """Records once read by the language model, and merged: their claims are dropped and their
    step reopened. An event is only deleted when it held nothing but such claims and no
    analyst decided on it."""
    kinds = select(Source.id).where(Source.kind.in_(CATEGORY))
    read = select(Document.id).where(Document.source_id.in_(kinds))
    wrong = session.scalars(
        select(Claim).where(Claim.document_id.in_(read), Claim.extractor == "llm")
    ).all()
    claims = [c.id for c in wrong]
    gone, kept = remove_claims(session, wrong)
    without = select(Claim.document_id).where(Claim.document_id.in_(read))
    reopened = session.scalars(
        delete(ProcessingStep)
        .where(
            ProcessingStep.step == "claims",
            ProcessingStep.document_id.in_(read),
            ProcessingStep.document_id.not_in(without),
        )
        .returning(ProcessingStep.document_id)
    ).all()
    for category in set(CATEGORY.values()):
        same = [k for k, v in CATEGORY.items() if v == category]
        session.execute(
            update(Event)
            .where(
                Event.category_status != "validated",
                Event.id.in_(
                    select(Claim.event_id)
                    .join(Document, Document.id == Claim.document_id)
                    .join(Source, Source.id == Document.source_id)
                    .where(Source.kind.in_(same), Claim.event_id.is_not(None))
                ),
            )
            .values(category=category, category_model=RECORD, category_status="automatic")
        )
    return {
        "claims_dropped": len(claims),
        "events_dropped": len(gone),
        "events_kept": len(kept),
        "records_reopened": len(reopened),
    }

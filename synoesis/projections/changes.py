"""What a change does: passages indexed again, cached answers dropped, briefs corrected."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from synoesis.agents.answer_cache import AnswerCache
from synoesis.core import changes
from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import get_redis
from synoesis.core.models import Claim, DailyBrief
from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue

log = logging.getLogger(__name__)
NOTE = "Une preuve a été modifiée ou retirée par sa source : {n} phrase(s) enlevée(s)."


def correct_brief(document_id: str) -> int:
    """The latest brief loses the sentences that only a withdrawn article supported. The
    living briefs and the country profiles are read from the events: they follow by themselves."""
    with session_scope() as session:
        brief = session.scalar(select(DailyBrief).order_by(DailyBrief.generated_at.desc()).limit(1))
        facts = list((brief.payload or {}).get("facts") or []) if brief else []
        cited = [f for f in facts if any(c["document_id"] == document_id for c in f["citations"])]
        if brief is None or not cited:
            return 0
        held = set(
            session.scalars(
                select(Claim.document_id).where(
                    Claim.event_id.in_([f["event_id"] for f in cited]),
                    Claim.withdrawn_at.is_(None),
                )
            )
        )
        left = {str(i) for i in held}
        kept, lost = [], 0
        for fact in facts:
            if fact in cited:
                fact = {
                    **fact,
                    "citations": [c for c in fact["citations"] if c["document_id"] in left],
                }
                if not fact["citations"]:
                    lost += 1
                    continue
            kept.append(fact)
        brief.payload = {**brief.payload, "facts": kept}
        if lost:
            brief.payload["removed"] = int(brief.payload.get("removed") or 0) + lost
            brief.payload["note"] = NOTE.format(n=lost)
        flag_modified(brief, "payload")
        return lost


class ChangeHandler:
    def __init__(self, cache: AnswerCache) -> None:
        self.cache = cache

    def __call__(self, kind: str, identifier: str, payload: dict[str, Any]) -> None:
        if kind == changes.MODEL_VERSION:
            self.cache.clear()
            return
        family = {
            changes.DOCUMENT_UPDATED: "document", changes.DOCUMENT_RETRACTED: "document",
            changes.TRANSLATION_UPDATED: "document", changes.ENTITY_MERGED: "entity",
            changes.ENTITY_SPLIT: "entity", changes.SOURCE_STATUS: "source",
        }.get(kind)  # fmt: skip
        if family:
            self.cache.invalidate(family, identifier)
        for other in payload.get("also") or []:
            self.cache.invalidate(family or "entity", str(other))
        if kind == changes.CLAIM_STATUS:
            self.cache.invalidate("document", str(payload.get("document_id")))
            if payload.get("event_id"):
                self.cache.invalidate("event", str(payload["event_id"]))
            if payload.get("withdrawn"):
                correct_brief(str(payload.get("document_id")))
        if kind == changes.DOCUMENT_UPDATED:
            with session_scope() as session:
                enqueue(session, "document", identifier, DOCUMENT_INDEXED, {"reason": "updated"})
        if kind in (changes.DOCUMENT_UPDATED, changes.DOCUMENT_RETRACTED):
            correct_brief(identifier)


def follow_changes(settings: Settings) -> int:
    """One turn: outbox to stream, then stream to effects."""
    client = get_redis(settings.redis_url)
    with session_scope() as session:
        changes.relay(session, client)
    return changes.consume(client, ChangeHandler(AnswerCache(client)))


def tell_versions(settings: Settings) -> bool:
    """At start: another model, prompt or cutting makes the kept answers those of before."""
    from synoesis.agents.answer_cache import versions

    client, key = get_redis(settings.redis_url), "synoesis:versions"
    now, before = versions(settings), client.get(key)
    if before == now:
        return False
    client.set(key, now)
    if before is None:
        return False
    with session_scope() as session:
        changes.tell(session, changes.MODEL_VERSION, "local", {"from": before, "to": now})
    return True

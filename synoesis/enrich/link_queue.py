"""Links the actors to Wikidata after the reading, one request a second, outside of the heavy
place. The reading itself only uses the answers already kept: waiting for the network there
made a document four times longer to read."""

from __future__ import annotations

import logging
import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.core.models import Chunk, Document, Entity, EntityMerge, Mention
from synoesis.enrich.entity_merge import ACTORS, AUTO, MERGED, merge
from synoesis.enrich.linking import EntityLinker, LinkResult
from synoesis.enrich.text import context_window

log = logging.getLogger(__name__)
TRIED = "link_tried"
BATCH = 300


def _waiting(session: Session) -> list[uuid.UUID]:
    """Actors never looked for, the most quoted first."""
    return list(
        session.scalars(
            select(Entity.id)
            .where(
                Entity.entity_type.in_(ACTORS), Entity.wikidata_qid.is_(None),
                Entity.mention_count >= 2, Entity.meta[TRIED].astext.is_(None),
                Entity.meta[MERGED].astext.is_(None),
            )
            .order_by(Entity.mention_count.desc())
            .limit(BATCH)
        )
    )  # fmt: skip


def _search(session: Session, entity: Entity, linker: EntityLinker) -> LinkResult | None:
    found = session.execute(
        select(Mention, Chunk.text, Document.language, Document.countries)
        .join(Chunk, Chunk.id == Mention.chunk_id)
        .join(Document, Document.id == Mention.document_id)
        .where(Mention.entity_id == entity.id)
        .order_by(Mention.score.desc())
        .limit(1)
    ).first()
    if found is None:
        return None
    mention, body, language, countries = found
    around = context_window(body, mention.start, mention.end)
    return linker.link(
        mention.text, around, language or "en", entity.entity_type, list(countries or [])
    )


def apply(session: Session, entity: Entity, result: LinkResult | None) -> str:
    """Write the answer on the entity, or join it to the one that already has this element."""
    entity.meta = {**(entity.meta or {}), TRIED: datetime.now(UTC).isoformat("T", "seconds")}
    flag_modified(entity, "meta")
    if result is None or result.qid is None:
        entity.link_confidence = result.confidence if result else None
        return "sans correspondance"
    key = f"wd:{result.qid}"
    same = session.scalar(select(Entity).where(Entity.norm_key == key))
    if same is not None:
        pair = {same.id, entity.id}
        undone = session.scalar(
            select(EntityMerge.id)
            .where(
                EntityMerge.kept_id.in_(pair), EntityMerge.merged_id.in_(pair),
                EntityMerge.undone_at.is_not(None),
            )
            .limit(1)
        )  # fmt: skip
        if undone or (same.meta or {}).get(MERGED):
            return "laissée séparée"
        merge(session, same, entity, AUTO, f"même élément Wikidata ({result.qid})")
        return "réunie"
    entity.wikidata_qid, entity.norm_key = result.qid, key
    entity.description, entity.link_confidence = result.description, result.confidence
    return "liée"


def link_pending(
    settings: Settings,
    linker_of: Callable[[Session], EntityLinker | None],
    max_seconds: float = 600,
) -> dict[str, int]:
    deadline, out = time.monotonic() + max_seconds, Counter[str]()
    with session_scope(readonly=True) as session:
        ids = _waiting(session)
    for entity_id in ids:
        if time.monotonic() > deadline:
            break
        try:
            with session_scope() as session:
                entity, linker = session.get(Entity, entity_id), linker_of(session)
                if entity is None or linker is None or entity.wikidata_qid:
                    continue
                out[apply(session, entity, _search(session, entity, linker))] += 1
        except httpx.HTTPError as exc:
            code = getattr(getattr(exc, "response", None), "status_code", type(exc).__name__)
            out["refus"] += 1
            log.warning("Wikidata refused (%s): linking goes on at the next pass", code)
            break
        except Exception:
            log.exception("entity %s not linked", entity_id)
            out["erreur"] += 1
    return dict(out)

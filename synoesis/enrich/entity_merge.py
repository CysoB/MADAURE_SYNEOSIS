"""One entity for one actor: merge two entities, undo a merge, split a wrong one.

A merge moves the mentions, claims, events and edges of an entity to another one and writes
what it moved in `entity_merges`. The merged row stays, empty, with `merged_into`: a new
mention of its name goes to the entity that was kept, and an undo puts everything back.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.changes import ENTITY_MERGED, ENTITY_SPLIT, tell
from synoesis.core.models import Claim, Entity, EntityMerge, Event, Mention, Relation
from synoesis.enrich.known_names import is_actor_name, shared_identity
from synoesis.enrich.names import add_alias
from synoesis.enrich.text import norm_name

AUTO = "auto"
MERGED = "merged_into"
HOLDERS: tuple[tuple[str, type[Claim] | type[Event]], ...] = (("claims", Claim), ("events", Event))
ACTORS = ("person", "organization", "armed_group", "facility")


def current(session: Session, entity: Entity) -> Entity:
    """The entity that now stands for this one."""
    for _ in range(5):
        target = (entity.meta or {}).get(MERGED)
        found = session.get(Entity, uuid.UUID(target)) if target else None
        if found is None:
            return entity
        entity = found
    return entity


def _swap(session: Session, model: Any, ids: Iterable[Any], old: uuid.UUID, new: uuid.UUID) -> None:
    for row in session.scalars(select(model).where(model.id.in_(list(ids)))):
        row.entity_ids = list(dict.fromkeys(new if i == old else i for i in row.entity_ids or []))


def _rekey(relation: Relation, old: uuid.UUID, new: uuid.UUID) -> str:
    return relation.edge_key.replace(str(old), str(new))


def merge(session: Session, kept: Entity, merged: Entity, actor: str, reason: str) -> EntityMerge:
    if kept.id == merged.id:
        raise ValueError("an entity cannot be merged with itself")
    if any((e.meta or {}).get(MERGED) for e in (kept, merged)):
        raise ValueError("one of the entities is already merged")
    if "place" in (kept.entity_type, merged.entity_type):
        raise ValueError("places come from the gazetteer and are not merged")
    mentions = list(session.scalars(select(Mention.id).where(Mention.entity_id == merged.id)))
    held: dict[str, list[Any]] = {}
    for name, model in HOLDERS:
        rows = session.execute(
            select(model.id, model.entity_ids).where(model.entity_ids.contains([merged.id]))
        ).all()
        held[name] = [str(r[0]) for r in rows]
        # Rows that already held both: an undo must leave the kept entity in them.
        held[f"{name}_both"] = [str(r[0]) for r in rows if kept.id in r[1]]
        _swap(session, model, [r[0] for r in rows], merged.id, kept.id)
    session.execute(update(Mention).where(Mention.entity_id == merged.id).values(entity_id=kept.id))

    moved: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    relations = session.scalars(
        select(Relation).where(
            or_(Relation.src_entity_id == merged.id, Relation.dst_entity_id == merged.id)
        )
    ).all()
    for relation in relations:
        before = {
            "id": str(relation.id), "edge_key": relation.edge_key,
            "src": relation.src_entity_id == merged.id, "dst": relation.dst_entity_id == merged.id,
            "closed": False,
        }  # fmt: skip
        key = _rekey(relation, merged.id, kept.id)
        ends = {relation.src_entity_id, relation.dst_entity_id}
        twin = relation.recorded_to is None and session.scalar(
            select(func.count())
            .select_from(Relation)
            .where(Relation.edge_key == key, Relation.recorded_to.is_(None))
        )
        if relation.recorded_to is None and (twin or ends == {merged.id, kept.id}):
            relation.recorded_to = now  # the same edge exists, or it would link kept to itself
            before["closed"] = True
        else:
            relation.edge_key = key
            relation.src_entity_id = kept.id if before["src"] else relation.src_entity_id
            relation.dst_entity_id = kept.id if before["dst"] else relation.dst_entity_id
        moved.append(before)
        session.flush()

    row = EntityMerge(
        id=uuid.uuid4(), kept_id=kept.id, merged_id=merged.id, actor=actor, reason=reason,
        created_at=datetime.now(UTC),  # not the hour of the transaction: undoing needs the order
        snapshot={
            "kept": {"name": kept.name, "aliases": list(kept.aliases or []),
                     "mention_count": kept.mention_count},
            "merged": {"name": merged.name, "mention_count": merged.mention_count},
            "mentions": [str(m) for m in mentions],
            "relations": moved, **held,
        },
    )  # fmt: skip
    session.add(row)
    names = [*(kept.aliases or []), merged.name, *(merged.aliases or [])]
    kept.aliases = [n for n in dict.fromkeys(names) if n != kept.name][:50]
    kept.mention_count = (kept.mention_count or 0) + (merged.mention_count or 0)
    kept.last_seen = max(filter(None, (kept.last_seen, merged.last_seen)), default=None)
    merged.mention_count = 0
    merged.meta = {**(merged.meta or {}), MERGED: str(kept.id)}
    flag_modified(merged, "meta")
    add_alias(session, kept.id, merged.name, "merge")
    tell(session, ENTITY_MERGED, merged.id, {"also": [str(kept.id)]})
    session.flush()
    return row


def undo(session: Session, row: EntityMerge) -> None:
    if row.undone_at is not None:
        raise ValueError("this merge was already undone")
    later = session.scalar(
        select(func.count())
        .select_from(EntityMerge)
        .where(
            EntityMerge.undone_at.is_(None),
            EntityMerge.created_at > row.created_at,
            or_(EntityMerge.kept_id.in_([row.kept_id, row.merged_id]),
                EntityMerge.merged_id.in_([row.kept_id, row.merged_id])),
        )
    )  # fmt: skip
    if later:
        raise ValueError("undo the later merges of these entities first")
    kept, merged = session.get(Entity, row.kept_id), session.get(Entity, row.merged_id)
    if kept is None or merged is None:
        raise ValueError("one of the entities no longer exists")
    saved = row.snapshot
    session.execute(
        update(Mention).where(Mention.id.in_(saved["mentions"])).values(entity_id=merged.id)
    )
    for name, model in HOLDERS:
        both = set(saved[f"{name}_both"])
        items: Any = session.scalars(select(model).where(model.id.in_(saved[name])))
        for item in items:
            ids = list(item.entity_ids or [])
            if str(item.id) in both:
                ids.append(merged.id)
            else:
                ids = [merged.id if i == kept.id else i for i in ids]
            item.entity_ids = list(dict.fromkeys(ids))
    by_id = {
        str(r.id): r
        for r in session.scalars(
            select(Relation).where(Relation.id.in_([m["id"] for m in saved["relations"]]))
        )
    }
    for before in saved["relations"]:
        relation = by_id.get(before["id"])
        if relation is None:
            continue
        relation.edge_key = before["edge_key"]
        if before["src"]:
            relation.src_entity_id = merged.id
        if before["dst"]:
            relation.dst_entity_id = merged.id
        if before["closed"]:
            relation.recorded_to = None
        session.flush()
    moved = saved["merged"]["mention_count"] or 0
    kept.name = saved["kept"]["name"]
    kept.aliases = saved["kept"]["aliases"]
    kept.mention_count = max(0, (kept.mention_count or 0) - moved)
    merged.mention_count = moved
    merged.meta = {k: v for k, v in (merged.meta or {}).items() if k != MERGED}
    flag_modified(merged, "meta")
    from synoesis.core.models import EntityAlias

    alias = session.get(EntityAlias, (kept.id, norm_name(merged.name)))
    if alias is not None and alias.origin == "merge":
        session.delete(alias)
    row.undone_at = datetime.now(UTC)
    tell(session, ENTITY_SPLIT, row.kept_id, {"also": [str(row.merged_id)]})
    session.flush()


def split(session: Session, entity: Entity, surface: str) -> Entity:
    """The mentions written `surface` become an entity of their own: two people under one name."""
    wanted = norm_name(surface)
    mentions = [
        m
        for m in session.scalars(select(Mention).where(Mention.entity_id == entity.id))
        if norm_name(m.text) == wanted
    ]
    if not mentions or len(mentions) >= (entity.mention_count or 0):
        raise ValueError("this name covers none, or all, of the mentions")
    now = datetime.now(UTC)
    fresh = Entity(
        id=uuid.uuid4(),
        norm_key=f"{entity.entity_type}:split:{uuid.uuid4().hex[:8]}:{wanted}"[:200],
        name=mentions[0].text,
        entity_type=entity.entity_type,
        aliases=[],
        mention_count=len(mentions),
        first_seen=now,
        last_seen=now,
        meta={"split_from": str(entity.id)},
    )
    session.add(fresh)
    tell(session, ENTITY_SPLIT, entity.id, {"also": [str(fresh.id)]})
    session.flush()
    documents = {m.document_id for m in mentions}
    for mention in mentions:
        mention.entity_id = fresh.id
    entity.mention_count = (entity.mention_count or 0) - len(mentions)
    entity.aliases = [a for a in entity.aliases or [] if norm_name(a) != wanted]
    session.flush()
    # Documents where the first entity is still named keep it; the others change hands.
    still = set(
        session.scalars(
            select(Mention.document_id).where(
                Mention.entity_id == entity.id, Mention.document_id.in_(documents)
            )
        )
    )
    claims = session.scalars(
        select(Claim).where(
            Claim.document_id.in_(documents - still), Claim.entity_ids.contains([entity.id])
        )
    ).all()
    _swap(session, Claim, [c.id for c in claims], entity.id, fresh.id)
    session.flush()
    for event_id in {c.event_id for c in claims if c.event_id}:
        event = session.get(Event, event_id)
        if event is None:
            continue
        kept = session.scalar(
            select(func.count())
            .select_from(Claim)
            .where(Claim.event_id == event_id, Claim.entity_ids.contains([entity.id]))
        )
        ids = [i for i in event.entity_ids or [] if kept or i != entity.id]
        event.entity_ids = [*ids, fresh.id]
        if not kept:
            for relation in session.scalars(
                select(Relation).where(
                    Relation.src_entity_id == entity.id, Relation.dst_event_id == event_id
                )
            ):
                relation.edge_key = _rekey(relation, entity.id, fresh.id)
                relation.src_entity_id = fresh.id
    session.flush()
    return fresh


def identity(entity: Entity) -> str | None:
    """Two entities with the same identity are one. None: too little to say so."""
    open_name = entity.wikidata_qid is None or entity.entity_type in ("organization", "armed_group")
    if open_name and (known := shared_identity(entity.name, entity.entity_type)):
        return f"known:{known[1]}"
    key = norm_name(entity.name)
    if entity.entity_type in ("organization", "armed_group") and entity.wikidata_qid is None:
        return f"group:{key}" if len(key) >= 3 else None
    # A full name of the same type is one person; a single word may be several.
    return f"{entity.entity_type}:{key}" if len(key.split()) >= 2 else None


def merge_duplicates(session: Session, limit: int = 500) -> dict[str, int]:
    """Automatic merges, each one written in the history like a manual one."""
    entities = session.scalars(
        select(Entity).where(
            Entity.entity_type.in_(ACTORS), Entity.meta[MERGED].astext.is_(None),
            Entity.mention_count > 0,
        )
    ).all()  # fmt: skip
    undone = {
        frozenset(pair)
        for pair in session.execute(
            select(EntityMerge.kept_id, EntityMerge.merged_id).where(
                EntityMerge.undone_at.is_not(None)
            )
        ).tuples()
    }
    detached = _drop_false_actors(session, entities)
    groups: dict[str, list[Entity]] = defaultdict(list)
    for entity in entities:
        if entity.mention_count and (key := identity(entity)):
            groups[key].append(entity)
    done = doubtful = 0
    for key, rows in groups.items():
        if len(rows) < 2 or done >= limit:
            continue
        # Two Wikidata identifiers are two entities, or one badly linked: the machine cannot
        # tell, the analyst can. A name without identifier could then belong to either.
        linked = {e.wikidata_qid for e in rows if e.wikidata_qid}
        if len(linked) > 1:
            doubtful += 1
            continue
        kept = max(rows, key=lambda e: e.mention_count or 0)
        for other in rows:
            # A person undid this merge: the machine does not do it again.
            if other.id == kept.id or frozenset((kept.id, other.id)) in undone:
                continue
            merge(session, kept, other, AUTO, f"même identité ({key})")
            done += 1
        if key.startswith("known:"):
            known = shared_identity(kept.name, kept.entity_type)
            if known:
                kept.entity_type = known[0]
    return {
        "entities": len(entities),
        "merged": done,
        "doubtful": doubtful,
        "false_actors": detached,
    }


def separate_conflicts(session: Session) -> dict[str, int]:
    """Undo the automatic merges of entities with two different Wikidata identifiers. A later
    merge that stands in the way is undone, then made again. Every step stays in the history."""
    done = again = 0
    for row in _active(session):
        kept, merged = session.get(Entity, row.kept_id), session.get(Entity, row.merged_id)
        if row.actor != AUTO or kept is None or merged is None or row.undone_at is not None:
            continue
        if not (kept.wikidata_qid and merged.wikidata_qid):
            continue
        if kept.wikidata_qid == merged.wikidata_qid:
            continue
        mine = {row.kept_id, row.merged_id}
        later = [
            r for r in _active(session) if _rank(r) > _rank(row) and mine & {r.kept_id, r.merged_id}
        ]
        for other in later:  # newest first
            undo(session, other)
        undo(session, row)
        row.reason += " ; annulée : deux identifiants Wikidata différents"
        done += 1
        for other in reversed(later):
            a, b = session.get(Entity, other.kept_id), session.get(Entity, other.merged_id)
            if a and b and not (a.wikidata_qid and b.wikidata_qid):
                merge(session, a, b, other.actor, other.reason)
                again += 1
    session.flush()
    return {"separated": done, "made_again": again}


def _rank(row: EntityMerge) -> tuple[datetime, int]:
    """Merges made before v0.9 in one pass share one hour: the kept entity grew at each of them."""
    return row.created_at, row.snapshot["kept"]["mention_count"] or 0


def _active(session: Session) -> list[EntityMerge]:
    rows = session.scalars(select(EntityMerge).where(EntityMerge.undone_at.is_(None)))
    return sorted(rows, key=_rank, reverse=True)


def _drop_false_actors(session: Session, entities: Iterable[Entity]) -> int:
    """Datasets and common nouns leave the graph; their mentions stay in the documents."""
    now, count = datetime.now(UTC), 0
    for entity in entities:
        if is_actor_name(entity.name) or (
            entity.wikidata_qid and entity.name != entity.name.lower()
        ):
            continue
        session.execute(
            update(Mention).where(Mention.entity_id == entity.id).values(entity_id=None)
        )
        session.execute(
            update(Relation)
            .where(
                or_(Relation.src_entity_id == entity.id, Relation.dst_entity_id == entity.id),
                Relation.recorded_to.is_(None),
            )
            .values(recorded_to=now)
        )
        for _, model in HOLDERS:
            rows: Any = session.scalars(select(model).where(model.entity_ids.contains([entity.id])))
            for row in rows:
                row.entity_ids = [i for i in row.entity_ids if i != entity.id]
        entity.mention_count = 0
        count += 1
    session.flush()
    return count

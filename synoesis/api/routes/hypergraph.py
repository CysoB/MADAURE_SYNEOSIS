"""Collective hypergraph reads. Binary relations stay on /graph."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import or_, select

from synoesis.analysis.hypergraph import (
    annotate_group,
    assign_stories,
    bridge_actors,
    compare_windows,
    document_count,
    ensemble_links,
    evolve_groups,
    frequent_actors,
    materialize_hyperedges,
    members_in_several_groups,
    recurrent_groups,
    rising_actors,
    role_changes,
)
from synoesis.core.db import session_scope
from synoesis.core.geo import country_from_name
from synoesis.core.models import (
    Claim,
    Document,
    Entity,
    EventCorrelation,
    FactionHypothesis,
    Hyperedge,
    Relation,
)

router = APIRouter(tags=["hypergraph"])
FLOOR = datetime(2026, 9, 1, tzinfo=UTC)
SPECIFIC = {
    "principal",
    "organizer",
    "participant",
    "institution",
    "party",
    "mediator",
    "target",
    "observer",
}


def _parse(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(422, "date ISO attendue") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _rows(session, start: datetime | None, end: datetime | None) -> list[Hyperedge]:
    rows = list(session.scalars(select(Hyperedge).where(Hyperedge.recorded_to.is_(None))))
    kept = []
    for row in rows:
        moment = row.valid_from
        if moment is not None and start is not None and moment < start:
            continue
        if moment is not None and end is not None and moment > end:
            continue
        kept.append(row)
    return kept


def _stories(session, event_ids: set[uuid.UUID]) -> dict[str, str]:
    if not event_ids:
        return {}
    pairs = session.scalars(
        select(EventCorrelation).where(
            EventCorrelation.recorded_to.is_(None),
            EventCorrelation.kind == "same_coverage",
            or_(
                EventCorrelation.left_event_id.in_(event_ids),
                EventCorrelation.right_event_id.in_(event_ids),
            ),
        )
    )
    links = []
    ids = {str(item) for item in event_ids}
    for row in pairs:
        left, right = str(row.left_event_id), str(row.right_event_id)
        if left in ids and right in ids:
            links.append((left, right))
    return assign_stories(sorted(ids), links)


def _documents(session, document_ids: set[uuid.UUID]) -> dict[str, dict]:
    if not document_ids:
        return {}
    rows = session.scalars(select(Document).where(Document.id.in_(document_ids)))
    return {
        str(row.id): {
            "source_id": row.source_id,
            "origin_cluster_id": str(row.origin_cluster_id),
            "duplicate_of": str(row.duplicate_of) if row.duplicate_of else None,
        }
        for row in rows
    }


def _role(raw) -> dict:
    if isinstance(raw, str):
        return {
            "role": "mentioned" if raw == "cité" else raw,
            "confidence": None,
            "justification": "Rôle hérité d'une version antérieure, sans justification "
            "d'assertion.",
            "claim_id": None,
            "quote": None,
        }
    if isinstance(raw, dict):
        return raw
    return {
        "role": "undetermined",
        "confidence": None,
        "justification": "Aucun rôle n'est enregistré pour cette entité.",
        "claim_id": None,
        "quote": None,
    }


def _analysis_edges(rows: list[Hyperedge], story_of: dict[str, str]) -> list[dict]:
    edges = []
    for row in rows:
        edges.append(
            {
                "id": str(row.id),
                "event_id": str(row.event_id),
                "signature": row.signature,
                "title": row.title,
                "story_id": story_of.get(str(row.event_id), str(row.event_id)),
                "members": [str(item) for item in row.member_ids or []],
                "roles": row.roles or {},
                "category": row.category,
                "confidence": row.confidence,
                "valid_from": row.valid_from,
                "document_ids": [str(item) for item in row.document_ids or []],
                "interaction_type": row.interaction_type,
            }
        )
    return edges


def _named(items: list, names: dict[str, str], limit: int = 8) -> list[dict]:
    packed = []
    for item in items[:limit]:
        member_ids = [str(member) for member in item.get("members") or []]
        packed.append(
            {
                "label": item.get("label")
                or ", ".join(names.get(member, member) for member in member_ids[:4]),
                "kind": item.get("kind"),
                "change": item.get("change"),
                "story_count": item.get("story_count"),
                "before_stories": item.get("before_stories"),
                "after_stories": item.get("after_stories"),
                "members": [
                    {"id": member, "name": names.get(member, member)} for member in member_ids[:8]
                ],
                "members_added": [
                    {"id": member, "name": names.get(member, member)}
                    for member in (item.get("members_added") or [])[:8]
                ],
                "members_removed": [
                    {"id": member, "name": names.get(member, member)}
                    for member in (item.get("members_removed") or [])[:8]
                ],
                "parts": item.get("parts") or [],
                "not_a_faction": True,
            }
        )
    return packed


def _pack(
    rows: list[Hyperedge],
    session,
    country: str | None,
    category: str | None,
    entity_type: str | None,
    interaction_type: str | None,
    min_confidence: float,
) -> dict:
    story_of = _stories(session, {row.event_id for row in rows})
    analysis = _analysis_edges(rows, story_of)
    member_ids = {uuid.UUID(node) for edge in analysis for node in edge["members"]}
    entities = {
        item.id: item
        for item in session.scalars(
            select(Entity).where(Entity.id.in_(member_ids or {uuid.uuid4()}))
        )
    }
    claim_ids = {node for row in rows for node in (row.claim_ids or [])[:6]}
    claims = {
        item.id: item
        for item in session.scalars(select(Claim).where(Claim.id.in_(claim_ids or {uuid.uuid4()})))
    }
    document_ids = {uuid.UUID(node) for edge in analysis for node in edge["document_ids"]}
    documents = _documents(session, document_ids)
    names = {str(item.id): item.name for item in entities.values()}
    edges = []
    specific_roles = 0
    for row, raw in zip(rows, analysis, strict=True):
        if country and row.country_code != country.upper():
            continue
        if category and row.category != category:
            continue
        if interaction_type and row.interaction_type != interaction_type:
            continue
        if row.confidence < min_confidence:
            continue
        members = []
        for node in row.member_ids or []:
            entity = entities.get(node)
            if entity is None:
                continue
            role = _role((row.roles or {}).get(str(entity.id)))
            if role.get("role") in SPECIFIC:
                specific_roles += 1
            members.append(
                {
                    "id": str(entity.id),
                    "name": entity.name,
                    "type": entity.entity_type,
                    "country": entity.country_code
                    or (country_from_name(entity.name) if entity.entity_type == "place" else None),
                    "role": role.get("role") or "undetermined",
                    "role_confidence": role.get("confidence"),
                    "role_justification": role.get("justification"),
                    "role_claim_id": role.get("claim_id"),
                    "role_quote": role.get("quote"),
                }
            )
        if len(members) < 3:
            continue
        if entity_type and not any(member["type"] == entity_type for member in members):
            continue
        evidence = []
        for claim_id in (row.claim_ids or [])[:4]:
            claim = claims.get(claim_id)
            if claim is None:
                continue
            evidence.append(
                {
                    "claim_id": str(claim.id),
                    "document_id": str(claim.document_id),
                    "quote": (claim.quote or claim.text or "")[:240],
                    "predicate": claim.predicate,
                }
            )
        kept = {member["id"] for member in members}
        edges.append(
            {
                "id": str(row.id),
                "event_id": str(row.event_id),
                "signature": row.signature,
                "title": row.title,
                "interaction_type": row.interaction_type,
                "type_basis": (row.detail or {}).get("type_basis"),
                "type_reading": (row.detail or {}).get("type_reading"),
                "category": row.category,
                "country": row.country_code,
                "confidence": row.confidence,
                "valid_from": row.valid_from.isoformat() if row.valid_from else None,
                "story_id": raw["story_id"],
                "members": members,
                "member_ids": [member["id"] for member in members],
                "document_ids": [str(item) for item in (row.document_ids or [])[:8]],
                "evidence": evidence,
                "reading": (row.detail or {}).get("reading"),
                "noisy": bool((row.detail or {}).get("noisy")),
                "_members": kept,
                "_roles": row.roles or {},
                "_confidence": row.confidence,
                "_valid_from": row.valid_from,
                "_documents": [str(item) for item in row.document_ids or []],
            }
        )
    memberships = [(edge["id"], edge["_members"]) for edge in edges]
    story_by_edge = {edge["id"]: edge["story_id"] for edge in edges}
    found = recurrent_groups(memberships, story_by_edge)
    plain = [
        {
            "id": edge["id"],
            "event_id": edge["event_id"],
            "story_id": edge["story_id"],
            "members": edge["member_ids"],
            "category": edge["category"],
            "confidence": edge["_confidence"],
            "valid_from": edge["_valid_from"],
            "document_ids": edge["_documents"],
            "roles": edge["_roles"],
        }
        for edge in edges
    ]
    groups = []
    for group in found["groups"]:
        profile = annotate_group(group, plain, documents)
        profile["member_names"] = [names.get(item, item) for item in profile["members"]]
        profile["central_names"] = [names.get(item, item) for item in profile["central"]]
        profile["label"] = ", ".join(profile["member_names"][:4])
        profile["centrality_note"] = (
            "La place centrale compte les co-citations répétées. Elle ne mesure pas une "
            "importance stratégique."
        )
        groups.append(profile)
    structural = []
    for row in session.scalars(
        select(FactionHypothesis).where(FactionHypothesis.recorded_to.is_(None)).limit(8)
    ):
        structural.append(
            {
                "id": str(row.id),
                "kind": row.kind,
                "method": row.method,
                "members": [names.get(str(node), str(node)) for node in (row.member_ids or [])[:8]],
                "member_ids": [str(node) for node in (row.member_ids or [])[:8]],
                "reading": (row.detail or {}).get("reading")
                or "Hypothèse issue du graphe binaire. Ce n'est pas une faction réelle.",
                "not_a_faction": True,
            }
        )
    limits = []
    if not edges:
        limits.append("Aucune interaction collective à trois entités ou plus dans ce filtre.")
    elif specific_roles == 0:
        limits.append(
            "Aucune assertion de ce filtre ne justifie un rôle plus précis que la mention "
            "ou l'indéterminé."
        )
    visible = {member["id"] for edge in edges for member in edge["members"]}
    stance_rows = []
    if visible:
        stance_rows = list(
            session.scalars(
                select(Relation).where(
                    Relation.recorded_to.is_(None),
                    Relation.relation_type == "stance",
                    Relation.src_entity_id.is_not(None),
                    Relation.dst_entity_id.is_not(None),
                )
            )
        )
    stance_claim_ids = {claim_id for row in stance_rows for claim_id in (row.claim_ids or [])[:1]}
    stance_claims = {
        item.id: item
        for item in session.scalars(
            select(Claim).where(Claim.id.in_(stance_claim_ids or {uuid.uuid4()}))
        )
    }
    stances = []
    for row in stance_rows:
        source = str(row.src_entity_id)
        target = str(row.dst_entity_id)
        if source not in visible or target not in visible:
            continue
        claim = stance_claims.get((row.claim_ids or [None])[0])
        quote = ""
        if claim is not None:
            quote = claim.quote or claim.text or ""
        stances.append(
            {
                "source": source,
                "target": target,
                "stance": row.label,
                "confidence": row.confidence,
                "quote": quote,
                "claim_id": str(claim.id) if claim is not None else None,
            }
        )
    linked = ensemble_links(edges, stances)
    for edge in edges:
        for member in edge["members"]:
            member["home"] = linked["homes"].get(member["id"])
    if edges and not linked["country_links"]:
        limits.append(
            "Aucune hyperarête de ce filtre ne cite deux pays à la fois. Les cercles "
            "restent séparés."
        )
    if edges and not linked["entity_links"]:
        limits.append(
            "Aucune posture dont la citation porte encore l'indice n'est tracée entre les "
            "entités de ce filtre."
        )
    bridges = bridge_actors(groups, memberships)
    several = members_in_several_groups(groups)
    frequent = frequent_actors(plain)
    for edge in edges:
        edge.pop("_members", None)
        edge.pop("_roles", None)
        edge.pop("_confidence", None)
        edge.pop("_valid_from", None)
        edge.pop("_documents", None)
    return {
        "note": (
            "Une hyperarête relie les entités citées ensemble dans les assertions d'un même "
            "événement. "
            "Un rôle n'est affiché que si un verbe d'assertion le justifie. "
            "Les groupes restent des hypothèses : aucun n'est une faction."
        ),
        "edges": edges,
        "groups": groups,
        "group_reason": found["reason"],
        "bridges": [{"id": item, "name": names.get(item, item)} for item in bridges],
        "members_in_several_groups": [
            {"id": item, "name": names.get(item, item)} for item in several
        ],
        "frequent_actors": [
            {
                "id": item["id"],
                "name": names.get(item["id"], item["id"]),
                "hyperedges": item["hyperedges"],
            }
            for item in frequent
        ],
        "centrality_note": "Être souvent cité n'est pas une importance stratégique.",
        "structural_hypotheses": structural,
        "country_links": linked["country_links"],
        "entity_links": linked["entity_links"],
        "limits": limits,
    }


@router.get("/hypergraph")
def hypergraph(
    country: str | None = None,
    category: str | None = None,
    entity_type: str | None = None,
    interaction_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
) -> dict:
    start = _parse(date_from, FLOOR)
    end = _parse(date_to, datetime.now(UTC))
    with session_scope(readonly=True) as session:
        rows = _rows(session, start, end)
        return _pack(
            rows, session, country, category, entity_type, interaction_type, min_confidence
        )


@router.post("/hypergraph/rebuild")
def rebuild() -> dict:
    with session_scope() as session:
        return materialize_hyperedges(session)


@router.get("/hypergraph/compare")
def compare(
    a_from: str,
    a_to: str,
    b_from: str,
    b_to: str,
) -> dict:
    start_a, end_a = _parse(a_from, FLOOR), _parse(a_to, datetime.now(UTC))
    start_b, end_b = _parse(b_from, FLOOR), _parse(b_to, datetime.now(UTC))
    with session_scope(readonly=True) as session:
        left_rows = _rows(session, start_a, end_a)
        right_rows = _rows(session, start_b, end_b)
        story_of = _stories(session, {row.event_id for row in left_rows + right_rows})
        left = _analysis_edges(left_rows, story_of)
        right = _analysis_edges(right_rows, story_of)
        result = compare_windows(
            left,
            right,
            document_count(session, start_a, end_a),
            document_count(session, start_b, end_b),
        )
        left_groups = _window_groups(session, left)
        right_groups = _window_groups(session, right)
        changes = evolve_groups(left_groups, right_groups, result["volume_ratio"])
        changes["role_changes"] = role_changes(left, right)
        changes["rising"] = rising_actors(left, right)
        needed = set(result["members_added"] + result["members_removed"])
        for bucket in (
            "formed",
            "possible_coverage",
            "disappeared",
            "apparent_disappearance",
            "strengthened",
            "weakened",
        ):
            for item in changes[bucket]:
                needed.update(str(member) for member in item.get("members") or [])
        for item in changes["composition"]:
            needed.update(item.get("members_added") or [])
            needed.update(item.get("members_removed") or [])
        for item in changes["role_changes"] + changes["rising"]:
            needed.add(item["id"])
        names = {
            str(item.id): item.name
            for item in session.scalars(
                select(Entity).where(
                    Entity.id.in_(
                        {uuid.UUID(item) for item in needed if _uuid_ok(item)} or {uuid.uuid4()}
                    )
                )
            )
        }
    result["members_added"] = [
        {"id": item, "name": names.get(item, item)} for item in result["members_added"][:12]
    ]
    result["members_removed"] = [
        {"id": item, "name": names.get(item, item)} for item in result["members_removed"][:12]
    ]
    for key in ("appeared", "disappeared", "strengthened", "weakened"):
        result[key] = [
            {"title": item["title"], "event_id": item["event_id"], "confidence": item["confidence"]}
            for item in result[key][:8]
        ]
    result["group_changes"] = {
        key: _named(changes[key], names)
        for key in (
            "formed",
            "possible_coverage",
            "disappeared",
            "apparent_disappearance",
            "strengthened",
            "weakened",
            "fragmented",
            "composition",
        )
    }
    result["group_changes"]["coverage_caution"] = changes["coverage_caution"]
    result["role_changes"] = [
        {**item, "name": names.get(item["id"], item["id"])} for item in changes["role_changes"][:12]
    ]
    result["rising"] = [
        {**item, "name": names.get(item["id"], item["id"])} for item in changes["rising"][:12]
    ]
    return result


def _uuid_ok(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _window_groups(session, edges: list[dict]) -> list[dict]:
    memberships = [(edge["id"], set(edge["members"])) for edge in edges]
    story_of = {edge["id"]: edge["story_id"] for edge in edges}
    found = recurrent_groups(memberships, story_of)
    document_ids = {
        uuid.UUID(item) for edge in edges for item in edge["document_ids"] if _uuid_ok(item)
    }
    documents = _documents(session, document_ids)
    profiles = []
    for group in found["groups"]:
        if group["kind"] == "media_reprint":
            continue
        profile = annotate_group(group, edges, documents)
        profile["label"] = None
        profiles.append(profile)
    return profiles

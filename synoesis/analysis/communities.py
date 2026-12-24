"""Community hypotheses from the stored entity graph.

Louvain and modularity run on open entity-entity edges. A sparse graph, a weak
partition, or a community smaller than three members produces no group.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import networkx as nx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.models import EpistemicStatus, FactionHypothesis, Relation

METHOD = "graph-community-v1"
MIN_MODULARITY = 0.15


def community_kind(labels: list[str], relation_types: list[str]) -> str:
    """Name the grouping. A graph community is never promoted to a real faction."""
    stance_labels = [label for label in labels if label]
    if relation_types and all(kind == "co_mentioned" for kind in relation_types):
        return "cooccurrence"
    if stance_labels.count("ally") >= 2:
        return "documented_alliance"
    if "partner" in stance_labels and "ally" not in stance_labels:
        return "documented_partnership"
    if any(label in {"ally", "partner"} for label in stance_labels):
        return "operational_coalition"
    if any(label in {"hostile", "conflict"} for label in stance_labels):
        return "opposition"
    if stance_labels:
        return "interest_convergence"
    return "structural_community"


def detect(edges: list[tuple[str, str, float, str, str | None]]) -> dict:
    """edges: (left, right, weight, relation_type, label). Returns groups or an empty reason."""
    graph = nx.Graph()
    for left, right, weight, _kind, _label in edges:
        if left == right:
            continue
        if graph.has_edge(left, right):
            graph[left][right]["weight"] += weight
        else:
            graph.add_edge(left, right, weight=max(weight, 0.05))
    if graph.number_of_nodes() < 6 or graph.number_of_edges() < 4:
        return {"groups": [], "modularity": 0.0, "reason": "graphe trop peu dense"}
    parts = nx.community.louvain_communities(graph, weight="weight", seed=7)
    modularity = float(nx.community.modularity(graph, parts, weight="weight"))
    if modularity < MIN_MODULARITY:
        return {
            "groups": [],
            "modularity": round(modularity, 3),
            "reason": "modularité insuffisante",
        }
    groups = []
    for members in parts:
        if len(members) < 3:
            continue
        subgraph = graph.subgraph(members)
        internal = subgraph.number_of_edges()
        possible = len(members) * (len(members) - 1) / 2
        density = internal / possible if possible else 0.0
        if internal < 2 or density < 0.2:
            continue
        if not any(
            kind == "stance" and left in members and right in members
            for left, right, _weight, kind, _label in edges
        ):
            continue
        degree = dict(subgraph.degree())
        central = sorted(degree, key=degree.get, reverse=True)[:3]
        external = []
        labels = []
        types = []
        for left, right, _weight, kind, label in edges:
            inside = left in members and right in members
            touches = left in members or right in members
            if inside:
                types.append(kind)
                if label:
                    labels.append(label)
            elif touches:
                external.append((left, right, kind, label))
        groups.append(
            {
                "members": sorted(members),
                "central": central,
                "internal_edges": internal,
                "external_edges": len(external),
                "density": round(density, 3),
                "kind": community_kind(labels, types),
                "labels": sorted(set(labels)),
                "relation_types": sorted(set(types)),
            }
        )
    if not groups:
        return {
            "groups": [],
            "modularity": round(modularity, 3),
            "reason": "aucune communauté assez dense",
        }
    return {"groups": groups, "modularity": round(modularity, 3), "reason": ""}


def materialize_communities(session: Session) -> dict[str, int | float | str]:
    rows = session.scalars(
        select(Relation).where(
            Relation.recorded_to.is_(None),
            Relation.src_entity_id.is_not(None),
            Relation.dst_entity_id.is_not(None),
            or_(Relation.relation_type == "stance", Relation.relation_type == "co_mentioned"),
        )
    ).all()
    edges = [
        (
            str(row.src_entity_id),
            str(row.dst_entity_id),
            float(row.confidence or row.weight or 0.2),
            row.relation_type,
            row.label,
        )
        for row in rows
    ]
    found = detect(edges)
    now = datetime.now(UTC)
    seen: set[str] = set()
    written = 0
    previous = {
        row.signature: set(str(item) for item in row.member_ids)
        for row in session.scalars(
            select(FactionHypothesis).where(
                FactionHypothesis.recorded_to.is_(None),
                FactionHypothesis.method == METHOD,
            )
        )
    }
    evolved = 0
    for group in found["groups"]:
        digest = hashlib.sha1(",".join(group["members"]).encode()).hexdigest()[:16]
        signature = f"community:{digest}"
        seen.add(signature)
        members = set(group["members"])
        if previous and not any(
            len(members & old) / len(members | old) >= 0.5 for old in previous.values()
        ):
            evolved += 1
        claim_ids: list[uuid.UUID] = []
        for row in rows:
            ends = {str(row.src_entity_id), str(row.dst_entity_id)}
            if ends <= members:
                for claim_id in row.claim_ids or []:
                    if claim_id not in claim_ids:
                        claim_ids.append(claim_id)
        payload = dict(
            kind=group["kind"],
            label=(group["labels"][0] if group["labels"] else "community"),
            member_ids=[uuid.UUID(item) for item in group["members"]],
            central_ids=[uuid.UUID(item) for item in group["central"]],
            claim_ids=claim_ids[:24],
            event_ids=[],
            cohesion=group["density"],
            confidence=round(min(1.0, float(found["modularity"])), 2),
            valid_from=now,
            method=METHOD,
            epistemic_status=EpistemicStatus.hypothesis,
            detail={
                "modularity": found["modularity"],
                "internal_edges": group["internal_edges"],
                "external_edges": group["external_edges"],
                "density": group["density"],
                "algorithm": "louvain",
                "relation_types": sorted(set(group.get("relation_types") or [])),
                "stance_labels": group["labels"],
                "claim_count": len(claim_ids),
                "not_a_faction": True,
                "reading": (
                    "Communauté structurelle du graphe. Ce n'est pas une faction réelle. "
                    "Une alliance n'est retenue que si une posture d'alliance est déjà enregistrée."
                ),
            },
        )
        current = session.scalar(
            select(FactionHypothesis).where(
                FactionHypothesis.signature == signature,
                FactionHypothesis.recorded_to.is_(None),
            )
        )
        if current is None:
            session.add(FactionHypothesis(signature=signature, detected_at=now, **payload))
        else:
            for key, value in payload.items():
                setattr(current, key, value)
            flag_modified(current, "member_ids")
            flag_modified(current, "central_ids")
            flag_modified(current, "claim_ids")
            flag_modified(current, "detail")
        written += 1
    closed = 0
    for row in session.scalars(
        select(FactionHypothesis).where(
            FactionHypothesis.recorded_to.is_(None),
            FactionHypothesis.method == METHOD,
        )
    ):
        if row.signature not in seen:
            row.recorded_to = now
            closed += 1
    return {
        "groups": written,
        "closed": closed,
        "appeared": evolved,
        "modularity": found["modularity"],
        "reason": found["reason"],
    }

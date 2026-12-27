"""Collective interactions. A hyperedge exists only when one event's claims cite 3+ entities.

Binary relations are left on the entity graph. A shared event is not an alliance.
Roles and interaction types are assigned only from claim wording or an existing event
category. A missing pattern stays undetermined.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import networkx as nx
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.models import Claim, Document, Entity, EpistemicStatus, Event, Hyperedge

METHOD = "event-claim-hyperedge-v2"
MIN_MEMBERS = 3
SPECIFIC_ROLES = {
    "principal",
    "organizer",
    "participant",
    "institution",
    "party",
    "mediator",
    "target",
    "observer",
}

# Patterns are matched on accent-folded text. They name a role only when the verb is explicit.
_SUBJECT_ROLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "target",
        re.compile(r"\b((ont ete|a ete|ete|been|was|were) (sanctionn|tue|vise|kill|target)\w*)\b"),
    ),
    (
        "organizer",
        re.compile(r"\b(organise|organize|accueille|hosts|hosted|convoque|preside|chairs)\b"),
    ),
    ("mediator", re.compile(r"\b(medie|mediates|mediateur|mediator)\b")),
    ("observer", re.compile(r"\b(observe|observes|surveille|monitors)\b")),
    ("participant", re.compile(r"\b(participe|participates|pris part|took part)\b")),
    ("principal", re.compile(r"(a l'initiative|a dirige|a mene|led the|leads the)\b")),
    ("party", re.compile(r"\b(a signe|signed|signataire|partie prenante|partie a)\b")),
)
_PASSIVE = re.compile(r"\b(ete |been |was |were |sont |ont ete )")
_OBJECT_ROLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "target",
        re.compile(
            r"\b(sanctionn\w*|killed|tue\w*|frappe\w*|attaque\w*|attacks|cible\w*|targets|vise\w*|blesse\w*)\b"
        ),
    ),
    ("institution", re.compile(r"\b(concerne|concerns|releve de)\b")),
)
_TYPE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sanction", re.compile(r"\bsanction")),
    (
        "agreement",
        re.compile(r"\b(accord|traite|memorandum|cessez-le-feu|ceasefire|a signe|signed)\b"),
    ),
    ("negotiation", re.compile(r"\b(negoci|pourparlers|talks)\b")),
    ("cooperation", re.compile(r"\b(cooper|partenariat|partnership)\b")),
    ("commercial", re.compile(r"\b(contrat|vente|achat|appel d'offres)\b")),
    ("military", re.compile(r"\b(offensive|frappe|bombard|troupes|airstrike|militaire)\b")),
    ("incident", re.compile(r"\b(explosion|attentat|fusillade|killed|tue|tues)\b")),
    ("diplomatic", re.compile(r"\b(ambassadeur|sommet|diplomat)\b")),
)
_CATEGORY_TYPE = {
    "diplomacy": "diplomatic",
    "defense": "military",
    "political_violence": "incident",
    "economy": "economic",
    "domestic_politics": "institutional",
}


def _fold(text: str | None) -> str:
    raw = unicodedata.normalize("NFKD", text or "")
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", raw).casefold().strip()


def _name_in(name: str, text: str | None) -> bool:
    folded_name = _fold(name)
    if len(folded_name) < 4 or not text:
        return False
    folded = _fold(text)
    if len(folded_name) < 6:
        return re.search(rf"(?<!\w){re.escape(folded_name)}(?!\w)", folded) is not None
    return folded_name in folded


def _entity_names(entity: Any) -> list[str]:
    names = [getattr(entity, "name", "") or ""]
    names.extend(getattr(entity, "aliases", None) or [])
    return [name for name in names if name]


def _match_role(predicate: str, patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> str | None:
    folded = _fold(predicate)
    for role, pattern in patterns:
        if pattern.search(folded):
            return role
    return None


def _claim_bits(claim: Any) -> dict[str, Any]:
    quote = (getattr(claim, "quote", None) or getattr(claim, "text", None) or "")[:240]
    confidence = getattr(claim, "confidence", None)
    return {
        "id": str(getattr(claim, "id", "")),
        "subject": getattr(claim, "subject", None) or "",
        "predicate": getattr(claim, "predicate", None) or "",
        "object": getattr(claim, "object", None) or "",
        "quote": quote,
        "text": getattr(claim, "text", None) or "",
        "confidence": None if confidence is None else float(confidence),
        "category": getattr(claim, "category", None),
    }


def _cap(value: float, claim_confidence: float | None) -> float:
    if claim_confidence is not None:
        value = min(value, claim_confidence)
    return round(value, 2)


def assign_roles(
    members: list[Any], claims: list[Any], entities: dict[Any, Any]
) -> dict[str, dict[str, Any]]:
    """One role per member. Conflicting evidenced roles become undetermined."""
    parsed = [_claim_bits(claim) for claim in claims]
    roles: dict[str, dict[str, Any]] = {}
    for member in members:
        entity = entities.get(member)
        names = _entity_names(entity) if entity is not None else []
        entity_type = getattr(entity, "entity_type", None) if entity is not None else None
        candidates: list[dict[str, Any]] = []
        for claim in parsed:
            where = None
            if any(_name_in(name, claim["subject"]) for name in names):
                where = "subject"
            elif any(_name_in(name, claim["object"]) for name in names):
                where = "object"
            anchored = any(_name_in(name, claim["quote"] or claim["text"]) for name in names)
            role = None
            if where == "subject":
                role = _match_role(claim["predicate"], _SUBJECT_ROLES)
            elif where == "object" and not _PASSIVE.search(_fold(claim["predicate"])):
                role = _match_role(claim["predicate"], _OBJECT_ROLES)
            if role == "institution" and entity_type != "organization":
                role = None
            if role in SPECIFIC_ROLES:
                candidates.append(
                    {
                        "role": role,
                        "confidence": _cap(0.55 if anchored else 0.45, claim["confidence"]),
                        "justification": (
                            f"Le verbe « {claim['predicate'] or 'sans prédicat'} » place l'entité "
                            f"en {('sujet' if where == 'subject' else 'objet')} de l'assertion."
                        ),
                        "claim_id": claim["id"],
                        "quote": claim["quote"],
                    }
                )
            elif where is not None:
                candidates.append(
                    {
                        "role": "undetermined",
                        "confidence": _cap(0.25, claim["confidence"]),
                        "justification": "L'entité est le sujet ou l'objet de l'assertion, "
                        "mais le verbe ne désigne pas un rôle de la liste.",
                        "claim_id": claim["id"],
                        "quote": claim["quote"],
                    }
                )
            elif anchored:
                candidates.append(
                    {
                        "role": "mentioned",
                        "confidence": _cap(0.35, claim["confidence"]),
                        "justification": "Le nom apparaît dans le passage, sans rôle de "
                        "sujet ou d'objet.",
                        "claim_id": claim["id"],
                        "quote": claim["quote"],
                    }
                )
            else:
                candidates.append(
                    {
                        "role": "undetermined",
                        "confidence": _cap(0.15, claim["confidence"]),
                        "justification": "L'entité est liée à l'assertion sans ancrage du "
                        "nom dans le texte.",
                        "claim_id": claim["id"],
                        "quote": claim["quote"],
                    }
                )
        roles[str(member)] = _resolve_role(candidates)
    return roles


def _resolve_role(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    if not candidates:
        return {
            "role": "undetermined",
            "confidence": 0.15,
            "justification": "Aucune assertion ne porte cette entité.",
            "claim_id": None,
            "quote": None,
        }
    specific = [item for item in candidates if item["role"] in SPECIFIC_ROLES]
    distinct = {item["role"] for item in specific}
    if len(distinct) > 1:
        listed = ", ".join(sorted(distinct))
        return {
            "role": "undetermined",
            "confidence": round(min(item["confidence"] for item in specific), 2),
            "justification": f"Les assertions donnent des rôles différents ({listed}). "
            f"Aucun n'est retenu.",
            "claim_id": specific[0]["claim_id"],
            "quote": specific[0]["quote"],
            "alternatives": specific[:3],
        }
    if len(distinct) == 1:
        best = max(specific, key=lambda item: item["confidence"])
        return {
            key: best[key] for key in ("role", "confidence", "justification", "claim_id", "quote")
        }
    mentioned = next((item for item in candidates if item["role"] == "mentioned"), None)
    chosen = mentioned or candidates[0]
    return {
        key: chosen[key] for key in ("role", "confidence", "justification", "claim_id", "quote")
    }


def classify_interaction(category: str | None, claims: list[Any]) -> dict[str, Any]:
    """Prefer a verb in the predicate, then in the quote, then a narrow category fallback."""
    parsed = [_claim_bits(claim) for claim in claims]
    for field in ("predicate", "quote"):
        for claim in parsed:
            folded = _fold(claim[field])
            for name, pattern in _TYPE_PATTERNS:
                if pattern.search(folded):
                    return {
                        "interaction_type": name,
                        "type_basis": "claim",
                        "type_claim_id": claim["id"],
                        "type_reading": f"Type lu dans une assertion ({field}) : "
                        f"{claim['predicate'] or claim['quote'][:80]}.",
                    }
    fallback = _CATEGORY_TYPE.get(category or "")
    if fallback:
        return {
            "interaction_type": fallback,
            "type_basis": "category",
            "type_claim_id": None,
            "type_reading": (
                f"Type déduit de la catégorie de l'événement ({category}), "
                "pas d'un verbe d'interaction dans les assertions."
            ),
        }
    return {
        "interaction_type": "undetermined",
        "type_basis": "none",
        "type_claim_id": None,
        "type_reading": "Les assertions ne permettent pas de qualifier cette interaction.",
    }


def interaction_type(category: str | None) -> str:
    """Category-only label. Prefer classify_interaction when claims are available."""
    return _CATEGORY_TYPE.get(category or "", "undetermined")


def confidence_for(confirmation: str | None, member_count: int, stored: float | None) -> float:
    base = {"widely_reported": 0.75, "corroborated": 0.55}.get(confirmation or "", 0.35)
    if stored is not None:
        base = min(base, float(stored)) if stored < base else base
    if member_count > 12:
        base = min(base, 0.3)
    return round(base, 2)


def build_candidates(
    events: list[Any], claims: list[Any], entities: list[Any] | None = None
) -> list[dict[str, Any]]:
    """Keep an event only when at least three of its entities are also on its claims."""
    by_entity = {entity.id: entity for entity in entities or []}
    by_event: dict[Any, list[Any]] = defaultdict(list)
    for claim in claims:
        if claim.event_id is not None:
            by_event[claim.event_id].append(claim)
    found = []
    for event in events:
        event_claims = by_event.get(event.id, [])
        cited: set[Any] = set()
        claim_ids: list[Any] = []
        document_ids: list[Any] = []
        for claim in event_claims:
            cited.update(claim.entity_ids or [])
            claim_ids.append(claim.id)
            if claim.document_id not in document_ids:
                document_ids.append(claim.document_id)
        members = []
        for node in event.entity_ids or []:
            if node in cited and node not in members:
                members.append(node)
        if len(members) < MIN_MEMBERS:
            continue
        typed = classify_interaction(event.category, event_claims)
        noisy = len(members) > 12
        found.append(
            {
                "event_id": event.id,
                "signature": f"event:{event.id}",
                "title": event.title,
                "category": event.category,
                "country_code": event.country_code,
                "interaction_type": typed["interaction_type"],
                "type_basis": typed["type_basis"],
                "type_claim_id": typed["type_claim_id"],
                "type_reading": typed["type_reading"],
                "members": members,
                "roles": assign_roles(members, event_claims, by_entity),
                "claim_ids": claim_ids,
                "document_ids": document_ids,
                "confidence": confidence_for(
                    event.confirmation_level, len(members), event.confidence
                ),
                "valid_from": event.time_from,
                "valid_to": event.time_to,
                "noisy": noisy,
            }
        )
    return found


def assign_stories(event_ids: list[str], same_coverage: list[tuple[str, str]]) -> dict[str, str]:
    """Events that share a collected document are one story, not two interactions."""
    parent = {event_id: event_id for event_id in event_ids}

    def find(event_id: str) -> str:
        while parent[event_id] != event_id:
            parent[event_id] = parent[parent[event_id]]
            event_id = parent[event_id]
        return event_id

    for left, right in same_coverage:
        if left not in parent or right not in parent:
            continue
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left
    return {event_id: find(event_id) for event_id in event_ids}


def recurrent_groups(
    memberships: list[tuple[str, set[str]]],
    story_of: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Communities of entities that share at least two collective events.

    Two hyperedges of the same document coverage count as one story. The result stays a hypothesis.
    """
    stories = story_of or {}
    incidence: dict[str, set[str]] = defaultdict(set)
    for edge_id, members in memberships:
        for member in members:
            incidence[member].add(edge_id)
    graph = nx.Graph()
    pair_edges: dict[frozenset[str], set[str]] = {}
    entities = list(incidence)
    for index, left in enumerate(entities):
        for right in entities[index + 1 :]:
            shared = incidence[left] & incidence[right]
            if len(shared) >= 2:
                graph.add_edge(
                    left, right, weight=len({stories.get(edge, edge) for edge in shared})
                )
                pair_edges[frozenset((left, right))] = set(shared)
    if graph.number_of_nodes() < 3 or graph.number_of_edges() < 2:
        return {"groups": [], "reason": "pas assez d'interactions collectives répétées"}
    parts = nx.community.louvain_communities(graph, weight="weight", seed=7)
    groups = []
    for members in parts:
        if len(members) < 3:
            continue
        edge_ids: set[str] = set()
        for index, left in enumerate(list(members)):
            for right in list(members)[index + 1 :]:
                edge_ids |= pair_edges.get(frozenset((left, right)), set())
        story_ids = {stories.get(edge, edge) for edge in edge_ids}
        common: set[str] | None = None
        for member in members:
            member_stories = {stories.get(edge, edge) for edge in incidence[member]}
            common = member_stories if common is None else common & member_stories
        shared_stories = common or set()
        if len(story_ids) <= 1:
            kind = "media_reprint"
            reading = (
                "Ces entités ne se recroisent que dans une même couverture documentaire. "
                "C'est une reprise du même événement, pas une interaction répétée ni une faction."
            )
        elif len(shared_stories) >= 2:
            kind = "recurrent_interaction"
            reading = (
                "Ces entités reviennent ensemble dans au moins deux couvertures distinctes. "
                "C'est une interaction répétée, pas une faction."
            )
        else:
            pairwise = []
            member_list = list(members)
            for index, left in enumerate(member_list):
                left_stories = {stories.get(edge, edge) for edge in incidence[left]}
                for right in member_list[index + 1 :]:
                    pairwise.append(
                        len(left_stories & {stories.get(edge, edge) for edge in incidence[right]})
                    )
            if not pairwise or max(pairwise) < 2:
                continue
            kind = "repeated_cooccurrence"
            reading = (
                "Des paires se recroisent dans plusieurs couvertures distinctes, sans qu'un "
                "même trio "
                "soit cité ensemble deux fois. Ce n'est pas une coalition."
            )
        degree = dict(graph.subgraph(members).degree(weight="weight"))
        groups.append(
            {
                "members": sorted(members),
                "central": sorted(degree, key=lambda item: degree[item], reverse=True)[:3],
                "kind": kind,
                "shared_edges": sorted(shared_stories),
                "edge_ids": sorted(edge_ids),
                "story_ids": sorted(story_ids),
                "reading": reading,
                "not_a_faction": True,
            }
        )
    if not groups:
        return {"groups": [], "reason": "aucune répétition collective assez nette"}
    return {"groups": groups, "reason": ""}


def coverage_stats(document_ids: list[str], documents: dict[str, dict[str, Any]]) -> dict[str, int]:
    """A duplicate copy and a shared origin do not count as a new independent source."""
    sources: set[str] = set()
    origins: set[str] = set()
    duplicates = 0
    for document_id in document_ids:
        document = documents.get(str(document_id))
        if document is None:
            continue
        if document.get("duplicate_of"):
            duplicates += 1
            continue
        if document.get("source_id"):
            sources.add(str(document["source_id"]))
        origins.add(
            str(document.get("origin_cluster_id") or document.get("source_id") or document_id)
        )
    return {
        "documents": len(document_ids),
        "independent_sources": len(sources),
        "independent_origins": len(origins),
        "duplicate_documents": duplicates,
    }


def annotate_group(
    group: dict[str, Any], edges: list[dict[str, Any]], documents: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Counts for one hypothetical group. Story ids collapse reprints of the same coverage."""
    members = set(group["members"])
    touching = [edge for edge in edges if len(members & set(edge.get("members") or [])) >= 2]
    if not touching:
        touching = [edge for edge in edges if edge.get("id") in set(group.get("edge_ids") or [])]
    document_ids: list[str] = []
    seen_docs: set[str] = set()
    for edge in touching:
        for document_id in edge.get("document_ids") or []:
            if str(document_id) not in seen_docs:
                seen_docs.add(str(document_id))
                document_ids.append(str(document_id))
    stats = coverage_stats(document_ids, documents)
    categories = Counter(edge.get("category") or "other" for edge in touching)
    moments = [edge["valid_from"] for edge in touching if edge.get("valid_from") is not None]
    confidences = [
        float(edge["confidence"]) for edge in touching if edge.get("confidence") is not None
    ]
    story_ids = {str(edge.get("story_id") or edge.get("id")) for edge in touching}
    event_ids = sorted({str(edge.get("event_id")) for edge in touching if edge.get("event_id")})
    span_days = 0
    period_from = min(moments).isoformat() if moments else None
    period_to = max(moments).isoformat() if moments else None
    if len(moments) >= 2:
        span_days = max(0, (max(moments) - min(moments)).days)
    if len(story_ids) <= 1:
        frequency = "une seule couverture distincte"
    elif span_days:
        frequency = f"{len(story_ids)} couvertures distinctes sur {span_days} jours"
    else:
        frequency = f"{len(story_ids)} couvertures distinctes"
    return {
        **group,
        "hyperedge_count": len(touching),
        "event_count": len(event_ids),
        "story_count": len(story_ids),
        "document_count": stats["documents"],
        "independent_sources": stats["independent_sources"],
        "independent_origins": stats["independent_origins"],
        "duplicate_documents": stats["duplicate_documents"],
        "categories": [
            {"category": name, "count": count} for name, count in categories.most_common(3)
        ],
        "period_from": period_from,
        "period_to": period_to,
        "frequency": frequency,
        "confidence": round(statistics.median(confidences), 2) if confidences else 0.0,
        "event_ids": event_ids[:8],
        "not_a_faction": True,
    }


def bridge_actors(
    groups: list[dict[str, Any]], memberships: list[tuple[str, set[str]]]
) -> list[str]:
    """Entities whose collective events touch more than one recurrent group.

    Louvain groups are disjoint, so this is a link between groups, not a second membership.
    """
    considered = [group for group in groups if group.get("kind") != "media_reprint"]
    group_of: dict[str, int] = {}
    for index, group in enumerate(considered):
        for member in group["members"]:
            group_of[member] = index
    touched: dict[str, set[int]] = defaultdict(set)
    for _edge_id, members in memberships:
        present = {group_of[member] for member in members if member in group_of}
        for member in members:
            if member in group_of:
                touched[member].update(present)
    return sorted(member for member, groups_touched in touched.items() if len(groups_touched) >= 2)


def members_in_several_groups(groups: list[dict[str, Any]]) -> list[str]:
    """Entities listed in more than one hypothetical group.

    Structural communities are usually disjoint."""
    seen: dict[str, int] = Counter()
    for group in groups:
        if group.get("kind") == "media_reprint":
            continue
        for member in set(group.get("members") or []):
            seen[str(member)] += 1
    return sorted(member for member, count in seen.items() if count >= 2)


def frequent_actors(edges: list[dict[str, Any]], minimum: int = 2) -> list[dict[str, Any]]:
    """Presence in several hyperedges. This is not strategic importance."""
    counts: Counter[str] = Counter()
    for edge in edges:
        for member in set(edge.get("members") or []):
            counts[str(member)] += 1
    return [
        {"id": member, "hyperedges": count}
        for member, count in counts.most_common(12)
        if count >= minimum
    ]


def volume_note(left_documents: int, right_documents: int) -> tuple[float | None, str]:
    volume_ratio = (right_documents / left_documents) if left_documents else None
    note = (
        "Les deux fenêtres sont comparées sur les hyperarêtes déjà justifiées par des assertions."
    )
    if volume_ratio is not None and volume_ratio >= 1.5:
        note = (
            "Le volume documentaire de la seconde fenêtre est nettement plus élevé. "
            "Une interaction nouvelle peut venir de la couverture, pas d'un changement réel."
        )
    elif volume_ratio is not None and volume_ratio <= 0.67:
        note = (
            "Le volume documentaire de la seconde fenêtre est plus faible. "
            "Une interaction absente peut manquer parce qu'elle n'a pas été couverte."
        )
    return volume_ratio, note


def compare_windows(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    left_documents: int,
    right_documents: int,
) -> dict[str, Any]:
    left_by = {item["signature"]: item for item in left}
    right_by = {item["signature"]: item for item in right}
    appeared = [right_by[key] for key in right_by if key not in left_by]
    disappeared = [left_by[key] for key in left_by if key not in right_by]
    strengthened = []
    weakened = []
    for key, item in right_by.items():
        previous = left_by.get(key)
        if previous is None:
            continue
        delta = float(item["confidence"]) - float(previous["confidence"])
        if delta >= 0.1:
            strengthened.append(item)
        elif delta <= -0.1:
            weakened.append(item)
    left_members = {member for item in left for member in item["members"]}
    right_members = {member for item in right for member in item["members"]}
    volume_ratio, note = volume_note(left_documents, right_documents)
    return {
        "appeared": appeared,
        "disappeared": disappeared,
        "strengthened": strengthened,
        "weakened": weakened,
        "members_added": sorted(right_members - left_members),
        "members_removed": sorted(left_members - right_members),
        "left_documents": left_documents,
        "right_documents": right_documents,
        "volume_ratio": volume_ratio,
        "note": note,
    }


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 0.0
    return len(left & right) / len(left | right)


def evolve_groups(
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
    volume_ratio: float | None,
) -> dict[str, Any]:
    """Match hypothetical groups across two windows.

    A new group during a coverage surge is not a formation."""
    left_sets = [set(group.get("members") or []) for group in left]
    right_sets = [set(group.get("members") or []) for group in right]
    pairs: list[tuple[float, int, int]] = []
    for left_index, left_members in enumerate(left_sets):
        for right_index, right_members in enumerate(right_sets):
            score = _jaccard(left_members, right_members)
            if score >= 0.6:
                pairs.append((score, left_index, right_index))
    pairs.sort(reverse=True)
    used_left: set[int] = set()
    used_right: set[int] = set()
    matched: list[tuple[int, int]] = []
    for _score, left_index, right_index in pairs:
        if left_index in used_left or right_index in used_right:
            continue
        used_left.add(left_index)
        used_right.add(right_index)
        matched.append((left_index, right_index))
    surge = volume_ratio is not None and volume_ratio >= 1.5
    drought = volume_ratio is not None and volume_ratio <= 0.67
    formed = []
    possible_coverage = []
    for index, group in enumerate(right):
        if index in used_right:
            continue
        target = possible_coverage if surge else formed
        target.append(
            {
                **group,
                "not_a_faction": True,
                "change": "possible_coverage" if surge else "formation",
            }
        )
    disappeared = []
    apparent = []
    fragmented = []
    for index, group in enumerate(left):
        if index in used_left:
            continue
        partials = [
            right[right_index]
            for right_index, members in enumerate(right_sets)
            if _jaccard(left_sets[index], members) >= 0.34
        ]
        if len(partials) >= 2:
            fragmented.append(
                {
                    "label": group.get("label"),
                    "members": group.get("members"),
                    "parts": [part.get("label") for part in partials],
                    "not_a_faction": True,
                    "change": "fragmentation",
                }
            )
            continue
        target = apparent if drought else disappeared
        target.append(
            {
                **group,
                "not_a_faction": True,
                "change": "apparent_disappearance" if drought else "disappearance",
            }
        )
    strengthened = []
    weakened = []
    composition = []
    for left_index, right_index in matched:
        before, after = left[left_index], right[right_index]
        before_stories = int(before.get("story_count") or 0)
        after_stories = int(after.get("story_count") or 0)
        if after_stories > before_stories:
            strengthened.append(
                {
                    **after,
                    "before_stories": before_stories,
                    "after_stories": after_stories,
                    "not_a_faction": True,
                }
            )
        elif after_stories < before_stories:
            weakened.append(
                {
                    **after,
                    "before_stories": before_stories,
                    "after_stories": after_stories,
                    "not_a_faction": True,
                }
            )
        added = sorted(right_sets[right_index] - left_sets[left_index])
        removed = sorted(left_sets[left_index] - right_sets[right_index])
        if added or removed:
            composition.append(
                {
                    "label": after.get("label") or before.get("label"),
                    "members_added": added,
                    "members_removed": removed,
                    "not_a_faction": True,
                }
            )
    return {
        "formed": formed,
        "possible_coverage": possible_coverage,
        "disappeared": disappeared,
        "apparent_disappearance": apparent,
        "strengthened": strengthened,
        "weakened": weakened,
        "fragmented": fragmented,
        "composition": composition,
        "coverage_caution": surge or drought,
    }


def role_changes(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A change counts only when both windows have a specific, non-conflicting role."""

    def best(edges: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        chosen: dict[str, dict[str, Any]] = {}
        for edge in edges:
            for member, raw in (edge.get("roles") or {}).items():
                if not isinstance(raw, dict) or raw.get("role") not in SPECIFIC_ROLES:
                    continue
                current = chosen.get(str(member))
                if current is None or float(raw.get("confidence") or 0) > float(
                    current.get("confidence") or 0
                ):
                    chosen[str(member)] = raw
        return chosen

    before, after = best(left), best(right)
    changes = []
    for member, later in after.items():
        earlier = before.get(member)
        if earlier is None or earlier.get("role") == later.get("role"):
            continue
        changes.append(
            {
                "id": member,
                "from": earlier["role"],
                "to": later["role"],
                "claim_id": later.get("claim_id"),
                "quote": later.get("quote"),
                "reading": "Les deux fenêtres documentent un rôle explicite, et ce rôle "
                "n'est pas le même.",
            }
        )
    return changes


def rising_actors(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entities present in more distinct stories in the second window."""

    def counts(edges: list[dict[str, Any]]) -> dict[str, set[str]]:
        found: dict[str, set[str]] = defaultdict(set)
        for edge in edges:
            story = str(edge.get("story_id") or edge.get("id"))
            for member in edge.get("members") or []:
                found[str(member)].add(story)
        return found

    before, after = counts(left), counts(right)
    rising = []
    for member, stories in after.items():
        earlier = len(before.get(member, set()))
        if len(stories) > earlier and len(stories) >= 2:
            rising.append({"id": member, "before": earlier, "after": len(stories)})
    rising.sort(key=lambda item: item["after"] - item["before"], reverse=True)
    return rising[:12]


def materialize_hyperedges(session: Session) -> dict[str, int]:
    events = list(session.scalars(select(Event)))
    claims = list(session.scalars(select(Claim).where(Claim.event_id.is_not(None))))
    member_ids = {node for event in events for node in (event.entity_ids or [])}
    known = list(session.scalars(select(Entity).where(Entity.id.in_(member_ids or {uuid.uuid4()}))))
    found = build_candidates(events, claims, known)
    now = datetime.now(UTC)
    seen = {item["signature"] for item in found}
    written = 0
    for item in found:
        payload = dict(
            event_id=item["event_id"],
            interaction_type=item["interaction_type"],
            category=item["category"],
            country_code=item["country_code"],
            title=item["title"],
            member_ids=item["members"],
            roles=item["roles"],
            claim_ids=item["claim_ids"],
            document_ids=item["document_ids"],
            confidence=item["confidence"],
            valid_from=item["valid_from"],
            valid_to=item["valid_to"],
            epistemic_status=EpistemicStatus.reported_claim,
            detail={
                "method": METHOD,
                "basis": "event_claims",
                "not_an_alliance": True,
                "noisy": item["noisy"],
                "type_basis": item["type_basis"],
                "type_claim_id": item["type_claim_id"],
                "type_reading": item["type_reading"],
                "reading": (
                    "Ces entités sont citées ensemble dans les assertions de cet événement. "
                    "Cela n'établit ni une alliance, ni une faction. " + item["type_reading"]
                ),
            },
        )
        current = session.scalar(
            select(Hyperedge).where(
                Hyperedge.signature == item["signature"], Hyperedge.recorded_to.is_(None)
            )
        )
        if current is None:
            session.add(
                Hyperedge(
                    id=uuid.uuid4(), signature=item["signature"], recorded_from=now, **payload
                )
            )
        else:
            for key, value in payload.items():
                setattr(current, key, value)
            flag_modified(current, "member_ids")
            flag_modified(current, "roles")
            flag_modified(current, "claim_ids")
            flag_modified(current, "document_ids")
            flag_modified(current, "detail")
        written += 1
    closed = 0
    for row in session.scalars(select(Hyperedge).where(Hyperedge.recorded_to.is_(None))):
        if row.signature not in seen:
            row.recorded_to = now
            closed += 1
    return {"written": written, "closed": closed}


_TENSION_TYPES = ("sanction", "military", "incident")
_RAPPORT_TYPES = ("cooperation", "agreement")
_EXCHANGE_TYPES = ("negotiation", "diplomatic")
_TYPE_LABEL = {
    "sanction": "Sanction",
    "military": "Militaire",
    "incident": "Incident",
    "cooperation": "Coopération",
    "agreement": "Accord",
    "negotiation": "Négociation",
    "diplomatic": "Diplomatique",
    "commercial": "Commerciale",
    "institutional": "Institutionnelle",
    "economic": "Économique",
    "undetermined": "Co-citation",
}
_STANCE_LABEL = {
    "ally": "Alliance",
    "partner": "Partenariat",
    "neutral": "Neutre",
    "rival": "Concurrence",
    "hostile": "Hostile",
    "conflict": "Conflit",
}
_WORLD_WAR = re.compile(
    r"\b((premiere|seconde|deuxieme|1re|2e)\s+)?guerre\s+mondiale\b|\bworld\s+war\b"
)
_STANCE_QUOTE = {
    "conflict": re.compile(r"\b(guerre|war|frappes?|airstrikes?|combat|invasions?|bombard\w*)\b"),
    "hostile": re.compile(
        r"\b(hostile|ennemi|enemy|condamne|condemns|sanctions?|rupture|menace|threat)\w*"
    ),
    "ally": re.compile(r"\b(allie|allies|alliance|soutien militaire)\b"),
    "partner": re.compile(r"\b(partenariat|partnership|cooperation|accord|treaty|agreement)\b"),
    "rival": re.compile(r"\b(rival|concurrent|competition)\w*"),
    "neutral": re.compile(r"\b(pourparlers|mediation|talks|ceasefire|cessez-le-feu)\b"),
}


def quote_supports_stance(text: str | None, label: str) -> bool:
    """A stored stance is drawn only when the quote still carries that cue as a word.

    `war` inside `warnings`, and a mention of a world war, do not count as a current conflict.
    """
    pattern = _STANCE_QUOTE.get(label)
    if pattern is None or not text:
        return False
    folded = _fold(text)
    if label == "conflict":
        folded = _WORLD_WAR.sub(" ", folded)
    return pattern.search(folded) is not None


def _member_home(member: dict, edge_countries: list[str]) -> str | None:
    if member.get("type") == "place" and member.get("country"):
        return str(member["country"])
    counts = Counter(code for code in edge_countries if code)
    if not counts:
        return member.get("country") or None
    return counts.most_common(1)[0][0]


def ensemble_links(edges: list[dict], stances: list[dict]) -> dict:
    """Country-to-country links and entity stance links for the ensemble view.

    A country link exists when one hyperedge cites both countries. Its label is the
    interaction type already stored. A stance is attached only when the quote still
    supports it. Neither link is an attested alliance or a declared hostility.
    """
    homes: dict[str, str] = {}
    appearances: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        event_country = edge.get("country") or ""
        for member in edge.get("members") or []:
            appearances[member["id"]].append(event_country)
    by_id = {member["id"]: member for edge in edges for member in edge.get("members") or []}
    for member_id, member in by_id.items():
        home = _member_home(member, appearances.get(member_id, []))
        if home:
            homes[member_id] = home

    pairs: dict[tuple[str, str], dict] = {}
    for edge in edges:
        countries = set()
        if edge.get("country"):
            countries.add(edge["country"])
        for member in edge.get("members") or []:
            home = homes.get(member["id"])
            if home:
                countries.add(home)
        ordered = sorted(countries)
        for index, left in enumerate(ordered):
            for right in ordered[index + 1 :]:
                bucket = pairs.setdefault(
                    (left, right),
                    {"types": [], "stories": set(), "ids": [], "titles": [], "stances": []},
                )
                kind = edge.get("interaction_type") or "undetermined"
                bucket["types"].append(kind)
                if edge.get("story_id"):
                    bucket["stories"].add(edge["story_id"])
                if edge.get("id") and edge["id"] not in bucket["ids"]:
                    bucket["ids"].append(edge["id"])
                    bucket["titles"].append(edge.get("title") or "")

    entity_links = []
    seen_stance: set[tuple[str, str, str]] = set()
    for stance in stances:
        label = stance.get("stance") or ""
        source = stance.get("source")
        target = stance.get("target")
        if not source or not target or source not in by_id or target not in by_id:
            continue
        if not quote_supports_stance(stance.get("quote"), label):
            continue
        marker = tuple([*sorted((source, target)), label])
        if marker in seen_stance:
            continue
        seen_stance.add(marker)
        left_home = homes.get(source)
        right_home = homes.get(target)
        entity_links.append(
            {
                "source": source,
                "target": target,
                "source_name": by_id[source].get("name") or source,
                "target_name": by_id[target].get("name") or target,
                "source_country": left_home,
                "target_country": right_home,
                "stance": label,
                "label": f"Indice : {_STANCE_LABEL.get(label, label).lower()}",
                "confidence": stance.get("confidence"),
                "quote": (stance.get("quote") or "")[:240],
                "claim_id": stance.get("claim_id"),
                "reading": (
                    "Posture inférée d'une assertion qui contient cet indice. "
                    "Ce n'est pas une alliance ni une hostilité attestée entre ces deux entités."
                ),
            }
        )
        if left_home and right_home and left_home != right_home:
            key = tuple(sorted((left_home, right_home)))
            bucket = pairs.setdefault(
                key,
                {"types": [], "stories": set(), "ids": [], "titles": [], "stances": []},
            )
            if label not in bucket["stances"]:
                bucket["stances"].append(label)

    country_links = []
    for (left, right), bucket in sorted(pairs.items()):
        types = bucket["types"]
        stances_here = bucket["stances"]
        tension_type = next((item for item in _TENSION_TYPES if item in types), None)
        rapport_type = next((item for item in _RAPPORT_TYPES if item in types), None)
        exchange_type = next((item for item in _EXCHANGE_TYPES if item in types), None)
        if tension_type or "conflict" in stances_here or "hostile" in stances_here:
            tone = "tension"
        elif "ally" in stances_here or "partner" in stances_here or rapport_type:
            tone = "rapprochement"
        elif "rival" in stances_here or exchange_type:
            tone = "echange"
        else:
            tone = "citation"
        if tension_type:
            label = _TYPE_LABEL[tension_type]
        elif "conflict" in stances_here:
            label = "Conflit"
        elif "hostile" in stances_here:
            label = "Hostile"
        elif "ally" in stances_here:
            label = "Alliance"
        elif rapport_type:
            label = _TYPE_LABEL[rapport_type]
        elif "partner" in stances_here:
            label = "Partenariat"
        elif "rival" in stances_here:
            label = "Concurrence"
        elif exchange_type:
            label = _TYPE_LABEL[exchange_type]
        elif types:
            label = _TYPE_LABEL.get(types[0], "Co-citation")
            if label == "Co-citation" or types[0] == "undetermined":
                label = "Co-citation"
        else:
            label = "Co-citation"
        story_count = len(bucket["stories"])
        country_links.append(
            {
                "a": left,
                "b": right,
                "label": label,
                "tone": tone,
                "interaction_types": sorted(set(types)),
                "stances": stances_here,
                "hyperedge_ids": bucket["ids"][:8],
                "titles": [title for title in bucket["titles"][:4] if title],
                "story_count": story_count,
                "reading": (
                    f"{left} et {right} sont cités dans la même interaction collective"
                    + (
                        f", sur {story_count} couverture{'s' if story_count > 1 else ''} "
                        f"distincte{'s' if story_count > 1 else ''}"
                        if story_count
                        else ""
                    )
                    + f". Le trait porte le libellé « {label} ». "
                    "Ce n'est pas une alliance ni une hostilité déclarée entre ces pays."
                ),
            }
        )
    return {"homes": homes, "country_links": country_links, "entity_links": entity_links}


def document_count(session: Session, start: datetime, end: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(Document)
            .where(func.coalesce(Document.published_at, Document.collected_at).between(start, end))
        )
        or 0
    )

"""Weak signals: something the base had never seen, for the analyst to sort.

A signal says that something is new *in what we collect*. It is never a fact, nor the name of
someone responsible. Sources added during the window are ignored: the first week of a new
source would otherwise make every one of its subjects look new."""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from synoesis.analysis.taxonomy import LABELS
from synoesis.core.models import Claim, Document, Entity, Event, Mention, WeakSignal
from synoesis.processing.segment import words

WINDOW = timedelta(days=7)
BURST_WINDOW = timedelta(days=2)
MIN_HISTORY = timedelta(days=21)  # before that, everything is new
MIN_DOCUMENTS, MIN_SOURCES = 3, 2
MIN_BURST_DOCUMENTS, MIN_BURST_SOURCES = 5, 3
BURST_RATIO, BURST_P = 4.0, 1e-5
ACTORS = ("person", "organization", "armed_group")
SOCIAL = ("bluesky", "telegram")
STATUSES = ("new", "watch", "confirmed", "dismissed")
WARNING = "Nouveau dans la collecte. Ce n'est ni un fait établi, ni une attribution."


@dataclass(frozen=True)
class Doc:
    id: uuid.UUID
    source: str
    at: datetime
    language: str | None
    title: str
    countries: tuple[str, ...]
    actors: tuple[uuid.UUID, ...] = ()


@dataclass
class Found:
    kind: str
    key: str
    title: str
    description: str
    score: float
    documents: list[Doc]
    country: str | None = None
    events: list[uuid.UUID] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


def settled(docs: Iterable[Doc], since: datetime) -> list[Doc]:
    """Documents of the sources already collected before the window."""
    docs = list(docs)
    first: dict[str, datetime] = {}
    for doc in docs:
        first[doc.source] = min(first.get(doc.source, doc.at), doc.at)
    return [d for d in docs if first[d.source] < since]


def _enough(
    docs: Sequence[Doc], documents: int = MIN_DOCUMENTS, sources: int = MIN_SOURCES
) -> bool:
    return len({d.id for d in docs}) >= documents and len({d.source for d in docs}) >= sources


def new_actors(docs: Sequence[Doc], names: dict[uuid.UUID, str], since: datetime) -> list[Found]:
    """An actor known elsewhere, or unknown, named for the first time about a country."""
    before: set[tuple[uuid.UUID, str]] = set()
    recent: dict[tuple[uuid.UUID, str], list[Doc]] = defaultdict(list)
    active = Counter(c for d in docs if d.at < since for c in d.countries)
    for doc in docs:
        # The first country is the one the document is about; the others are only mentioned.
        for country in doc.countries[:1]:
            for actor in doc.actors:
                if doc.at < since:
                    before.add((actor, country))
                else:
                    recent[(actor, country)].append(doc)
    out = []
    for (actor, country), found in recent.items():
        # A country hardly covered until now would make everyone new.
        if (actor, country) in before or not _enough(found) or active[country] < 20:
            continue
        out.append(
            Found(
                "new_actor",
                f"new_actor:{actor}:{country}",
                f"{names[actor]} · {country}",
                f"{names[actor]} n'avait jamais été cité à propos de ce pays par les sources "
                f"suivies avant la fenêtre ; {len(found)} documents le citent maintenant.",
                float(len({d.source for d in found})),
                found,
                country,
                detail={"entity": str(actor)},
            )
        )
    return out


def new_pairs(docs: Sequence[Doc], names: dict[uuid.UUID, str], since: datetime) -> list[Found]:
    """Two actors, both already known, named together for the first time."""
    known = Counter(a for d in docs if d.at < since for a in set(d.actors))
    before: set[tuple[uuid.UUID, uuid.UUID]] = set()
    recent: dict[tuple[uuid.UUID, uuid.UUID], list[Doc]] = defaultdict(list)
    for doc in docs:
        actors = sorted({a for a in doc.actors if known[a] >= 5}, key=str)
        if len(actors) > 12:  # a roundup names everyone
            continue
        for pair in combinations(actors, 2):
            if doc.at < since:
                before.add(pair)
            else:
                recent[pair].append(doc)
    out = []
    for (a, b), found in recent.items():
        if (a, b) in before or not _enough(found):
            continue
        out.append(
            Found(
                "new_pair", f"new_pair:{a}:{b}", f"{names[a]} et {names[b]}",
                f"Ces deux acteurs, déjà suivis séparément, sont cités ensemble pour la première "
                f"fois, dans {len(found)} documents. Cela ne dit rien de la nature du lien.",
                float(len({d.source for d in found})), found, _main_country(found),
                detail={"entities": [str(a), str(b)]},
            )
        )  # fmt: skip
    return out


def bursts(docs: Sequence[Doc], now: datetime) -> list[Found]:
    """Title words far more frequent than their past daily rate, within one language."""
    since = now - BURST_WINDOW
    by_language: dict[str, list[Doc]] = defaultdict(list)
    for doc in docs:
        by_language[(doc.language or "").split("-")[0]].append(doc)
    out = []
    for language, rows in by_language.items():
        recent = [d for d in rows if d.at >= since]
        past = [d for d in rows if d.at < since]
        if len(recent) < 20 or len(past) < 100:
            continue
        seen: dict[str, list[Doc]] = defaultdict(list)
        for doc in recent:
            for word in _terms(doc.title, language):
                seen[word].append(doc)
        usual = Counter(w for d in past for w in _terms(d.title, language))
        found = []
        for word, where in seen.items():
            expected = (usual[word] + 0.5) * len(recent) / len(past)
            p = _poisson_tail(len(where), expected)
            if (
                _enough(where, MIN_BURST_DOCUMENTS, MIN_BURST_SOURCES)
                and len(where) >= BURST_RATIO * expected
                and p < BURST_P
            ):
                found.append((p, word, where, expected))
        taken: list[set[uuid.UUID]] = []
        for p, word, where, expected in sorted(found, key=lambda f: f[0]):
            ids = {d.id for d in where}
            if any(len(ids & t) >= 0.6 * len(ids) for t in taken):
                continue  # another word of the same story
            taken.append(ids)
            week = now.date().isocalendar()
            out.append(
                Found(
                    "burst",
                    f"burst:{language}:{word}:{week.year}-{week.week}",
                    f"« {word} » ({language})",
                    f"Mot présent dans {len(where)} titres en deux jours, pour {expected:.1f} "
                    "attendus d'après la fréquence passée des mêmes sources.",
                    round(-math.log10(max(p, 1e-30)), 1),
                    where,
                    _main_country(where),
                    detail={"word": word, "expected": round(expected, 2), "p": p},
                )
            )
    return out


def first_events(events: Sequence[tuple[Event, Sequence[Doc]]], since: datetime) -> list[Found]:
    """First event of a category in a country, reported by several origins."""
    earlier: set[tuple[str, str]] = set()
    covered: Counter[str] = Counter()
    fresh: dict[tuple[str, str], list[tuple[Event, Sequence[Doc]]]] = defaultdict(list)
    for event, docs in events:
        if not event.country_code or event.category == "other":
            continue
        key = (event.category, event.country_code)
        if event.created_at < since:
            earlier.add(key)
            covered[event.country_code] += 1
        elif (event.independent_origins or 0) >= 2 and docs:
            fresh[key].append((event, docs))
    out = []
    for (category, country), found in fresh.items():
        if (category, country) in earlier or covered[country] < 5:
            continue
        documents = [d for _, docs in found for d in docs]
        label = LABELS.get(category, category)
        out.append(
            Found(
                "first_event",
                f"first_event:{category}:{country}",
                f"{label} · {country}",
                f"Premier événement de ce type enregistré dans ce pays : {found[0][0].title[:200]}",
                float(len({d.source for d in documents})),
                documents,
                country,
                [e.id for e, _ in found],
                {"category": category},
            )
        )
    return out


def _terms(title: str, language: str) -> set[str]:
    cjk = language in ("zh", "ja")
    return {
        w
        for w in words(title.lower(), language)
        if len(w) >= (2 if cjk or language == "ko" else 4) and not re.fullmatch(r"[\W\d_]+", w)
    }


def _poisson_tail(k: int, mean: float) -> float:
    """P(X >= k)."""
    term = math.exp(-mean)
    below = 0.0
    for i in range(k):
        below += term
        term *= mean / (i + 1)
    return max(1.0 - below, term if below >= 1.0 else 0.0, 1e-30)


def _main_country(docs: Sequence[Doc]) -> str | None:
    counts = Counter(d.countries[0] for d in docs if d.countries)
    return counts.most_common(1)[0][0] if counts else None


def detect(session: Session, now: datetime | None = None) -> dict[str, int]:
    """Find the signals of the window and store the new ones. Those an analyst already
    sorted keep their status: only their documents are updated."""
    now = now or datetime.now(UTC)
    since = now - WINDOW
    rows = session.execute(
        select(
            Document.id, Document.source_id, Document.published_at, Document.collected_at,
            Document.language, Document.title, Document.countries, Document.channel,
        ).where(
            Document.duplicate_of.is_(None),
            Document.injection_suspected.is_(False),
            Document.collected_at <= now,
        )
    ).all()  # fmt: skip
    actors: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    names: dict[uuid.UUID, str] = {}
    for doc_id, entity_id, name in session.execute(
        select(Mention.document_id, Entity.id, Entity.name)
        .join(Entity, Entity.id == Mention.entity_id)
        .where(Entity.entity_type.in_(ACTORS))
        .distinct()
    ).tuples():
        actors[doc_id].add(entity_id)
        names[entity_id] = name
    docs = [
        Doc(r.id, r.source_id, min(r.published_at or r.collected_at, r.collected_at), r.language,
            r.title, tuple(r.countries or ()), tuple(actors.get(r.id, ())))
        for r in rows
        if r.channel not in SOCIAL
    ]  # fmt: skip
    if not docs or now - min(d.at for d in docs) < MIN_HISTORY:
        return {"skipped": 1}
    kept = settled(docs, since)
    by_id = {d.id: d for d in kept}
    linked: dict[uuid.UUID, list[Doc]] = defaultdict(list)
    for event_id, doc_id in session.execute(
        select(Claim.event_id, Claim.document_id).where(Claim.event_id.is_not(None)).distinct()
    ).tuples():
        if event_id and doc_id in by_id:
            linked[event_id].append(by_id[doc_id])
    events = [(e, linked.get(e.id, [])) for e in session.scalars(select(Event))]
    found = [
        *new_actors(kept, names, since),
        *new_pairs(kept, names, since),
        *first_events(events, since),
        *bursts(settled(kept, now - BURST_WINDOW), now),
    ]
    for signal in found:
        store(session, signal, now)
    return dict(Counter(f.kind for f in found))


def store(session: Session, found: Found, now: datetime) -> None:
    documents = sorted({d.id for d in found.documents}, key=str)[:50]
    values = {
        "title": found.title[:300],
        "description": found.description,
        "country_code": found.country,
        "score": found.score,
        "detail": {**found.detail, "sources": sorted({d.source for d in found.documents})},
        "document_ids": documents,
        "event_ids": found.events[:50],
        "last_seen": now,
    }
    statement = insert(WeakSignal).values(
        id=uuid.uuid4(), kind=found.kind, key=found.key[:300], status="new",
        first_seen=min(d.at for d in found.documents), **values,
    )  # fmt: skip
    session.execute(statement.on_conflict_do_update(index_elements=["key"], set_=values))


def precision_at(rows: Sequence[WeakSignal], k: int) -> float | None:
    """Share of the k best-scored signals an analyst kept, among those already sorted."""
    decided = [r for r in rows if r.status in ("watch", "confirmed", "dismissed")]
    top = sorted(decided, key=lambda r: -r.score)[:k]
    return round(sum(r.status != "dismissed" for r in top) / len(top), 3) if top else None

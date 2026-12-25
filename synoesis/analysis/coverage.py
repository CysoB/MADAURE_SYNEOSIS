"""How different groups of sources cover one event.

It measures the coverage of an event, not the orientation of an outlet. Groups come from the
registry sheets, each with the evidence of its value. Every figure is computed; what cannot be
measured is said to be « non mesuré » with the reason.
"""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.agents.verification import atomize
from synoesis.analysis.disputes import Dispute, Statement, compare
from synoesis.analysis.reading import tone_of
from synoesis.core.models import (
    Chunk,
    Claim,
    Contradiction,
    Document,
    Entity,
    Event,
    EventCoverage,
    Mention,
    Source,
)
from synoesis.enrich.nli import EntailmentModel
from synoesis.ingest.core.ownership import LABELS, group_for
from synoesis.processing.arabic import normalize_arabic

VERSION = "coverage-2"
BASELINE_DAYS = 30
MIN_DOCUMENTS = 8  # below that, a missing group proves nothing
ALPHA = 0.05
MAX_FACTS = 36  # atomic facts compared (NLI is quadratic)
SAME_FACT = 0.80
MAYBE_SAME = 0.62
ENTAILS = 0.6
CONTRADICTS = 0.75
MIN_BODY = 160  # characters under which a headline cannot be checked
TONE_LANGUAGES = frozenset({"fr", "en"})
NOTE = (
    "Ces mesures décrivent la couverture d'un événement par les sources collectées, "
    "pas l'orientation d'un média."
)
_WORD = re.compile(r"[^\W\d_]{4,}")
_STOP = frozenset(
    [
        "avec",
        "dans",
        "pour",
        "plus",
        "mais",
        "leur",
        "leurs",
        "cette",
        "sont",
        "être",
        "ainsi",
        "après",
        "avant",
        "depuis",
        "comme",
        "entre",
        "elle",
        "elles",
        "ils",
        "nous",
        "vous",
        "tout",
        "tous",
        "toute",
        "toutes",
        "aussi",
        "selon",
        "sans",
        "sous",
        "vers",
        "dont",
        "mais",
        "était",
        "that",
        "with",
        "from",
        "this",
        "have",
        "will",
        "been",
        "were",
        "their",
        "which",
        "about",
        "after",
        "into",
        "over",
        "said",
        "than",
        "they",
        "more",
        "also",
        "what",
        "when",
        "where",
        "would",
        "could",
        "there",
        "التي",
        "الذي",
        "على",
        "إلى",
        "هذا",
        "هذه",
        "بعد",
        "قبل",
        "خلال",
        "وقد",
        "كما",
        "كان",
        "كانت",
        "عن",
        "من",
        "في",
        "ما",
        "لا",
        "أن",
        "إن",
    ]
)


class Gauge(BaseModel):
    key: str
    label: str
    documents: int
    sources: int
    share: float
    usual_share: float | None  # share of this group in the last 30 days
    p_value: float | None  # corrected; None when the volume is too small to test
    blind: bool


class CoverageSource(BaseModel):
    id: str
    name: str
    group: str
    group_label: str
    group_evidence: str | None  # where the group comes from; None: not filled in
    country: str | None
    language: str | None
    documents: int


class Article(BaseModel):
    document_id: str
    source_id: str
    source_name: str
    group: str
    language: str | None
    title: str
    excerpt: str
    url: str
    published_at: datetime | None
    facts: list[int] = Field(default_factory=list)
    omits: list[int] = Field(default_factory=list)  # shared facts it does not carry
    headline: str = "unmeasured"  # supported | exaggerated | contradicted | unmeasured
    headline_note: str = ""


class Fact(BaseModel):
    id: int
    text: str
    kind: str  # common | group_only | partial
    groups: list[str]
    sources: list[str]
    documents: list[str]


class Conflict(BaseModel):
    left: int | None
    right: int | None
    left_text: str
    right_text: str
    left_source: str
    right_source: str
    score: float
    kind: str = "statement"  # number, date, place, role, negation, opposite, statement
    reason: str = ""


class ActorTone(BaseModel):
    entity_id: str
    name: str
    group: str
    mentions: int
    tone: float | None  # -1 to 1; None when no sentence could be measured
    measured: int


class Term(BaseModel):
    group: str
    language: str
    word: str
    z: float
    count: int


class CoverageReport(BaseModel):
    event_id: str
    title: str
    country_code: str | None
    computed_at: datetime
    note: str = NOTE
    documents: int
    baseline_documents: int
    testable: bool
    ownership: list[Gauge]
    countries: list[Gauge]
    languages: list[Gauge]
    sources: list[CoverageSource]
    articles: list[Article]
    facts: list[Fact]
    conflicts: list[Conflict]
    actors: list[ActorTone]
    vocabulary: list[Term]
    limits: list[str]


# --- measures without a database ------------------------------------------------------------


def binomial_at_most(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ B(n, p)."""
    if not 0 < p < 1:
        return 1.0
    logs = (
        math.lgamma(n + 1)
        - math.lgamma(i + 1)
        - math.lgamma(n - i + 1)
        + i * math.log(p)
        + (n - i) * math.log1p(-p)
        for i in range(k + 1)
    )
    return min(1.0, sum(math.exp(x) for x in logs))


def gauges(
    observed: Counter[str],
    sources: dict[str, set[str]],
    usual: Counter[str],
    label: Callable[[str], str],
) -> list[Gauge]:
    """Share of each group, and the groups heard significantly less than usual."""
    n, base = sum(observed.values()), sum(usual.values())
    keys = sorted(
        set(observed) | {k for k, v in usual.items() if v / base >= 0.05} if base else observed
    )
    testable = n >= MIN_DOCUMENTS and base >= 50
    tests = max(1, sum(k != "unknown" for k in keys))
    out = []
    for key in keys:
        share = usual[key] / base if base else None
        p = None
        if testable and share is not None and key != "unknown":
            p = min(1.0, binomial_at_most(observed[key], n, share) * tests)  # Bonferroni
        out.append(
            Gauge(
                key=key,
                label=label(key),
                documents=observed[key],
                sources=len(sources.get(key, ())),
                share=round(observed[key] / n, 4) if n else 0.0,
                usual_share=None if share is None else round(share, 4),
                p_value=None if p is None else round(p, 5),
                blind=p is not None and p < ALPHA,
            )
        )
    return sorted(out, key=lambda g: (-g.documents, g.label))


def words(text: str) -> list[str]:
    folded = normalize_arabic(text.lower())
    return [w for w in _WORD.findall(folded) if w not in _STOP]


def distinctive(
    counts: dict[str, Counter[str]], background: Counter[str], top: int = 8, scale: float = 500.0
) -> dict[str, list[tuple[str, float, int]]]:
    """Log-odds ratio with an informative Dirichlet prior (Monroe, Colaresi and Quinn, 2008):
    words one group uses more than the others, given how common they are in general."""
    total = sum(background.values())
    if not total or len(counts) < 2:
        return {}
    out = {}
    for group, mine in counts.items():
        others: Counter[str] = Counter()
        for name, counter in counts.items():
            if name != group:
                others.update(counter)
        n_i, n_j = sum(mine.values()), sum(others.values())
        scored = []
        for word, y_i in mine.items():
            prior = scale * max(background[word], 0.5) / total
            y_j = others[word]
            delta = math.log((y_i + prior) / (n_i + scale - y_i - prior)) - math.log(
                (y_j + prior) / (n_j + scale - y_j - prior)
            )
            z = delta / math.sqrt(1 / (y_i + prior) + 1 / (y_j + prior))
            if z >= 1.96 and y_i >= 3:
                scored.append((word, round(z, 2), y_i))
        out[group] = sorted(scored, key=lambda row: -row[1])[:top]
    return out


@dataclass
class Atom:
    text: str
    document_id: str
    source_id: str
    group: str
    vector: np.ndarray
    language: str | None = None


@dataclass
class Cluster:
    atoms: list[Atom] = field(default_factory=list)

    @property
    def groups(self) -> set[str]:
        return {a.group for a in self.atoms}

    @property
    def documents(self) -> set[str]:
        return {a.document_id for a in self.atoms}

    @property
    def sources(self) -> set[str]:
        return {a.source_id for a in self.atoms}


def align(atoms: Sequence[Atom], nli: EntailmentModel | None) -> list[Cluster]:
    """Statements of the same fact. Close vectors are merged; doubtful ones only when each
    entails the other (or not at all without the NLI model)."""
    clusters: list[Cluster] = []
    for atom in atoms:
        best, score = None, 0.0
        for cluster in clusters:
            similarity = float(np.dot(atom.vector, cluster.atoms[0].vector))
            if similarity > score:
                best, score = cluster, similarity
        # A close vector says "same subject": the opposite statement is just as close.
        if best is not None and score >= MAYBE_SAME and not _dispute(atom, best.atoms[0], score):
            other = best.atoms[0].text
            if nli is None:
                same = score >= SAME_FACT
            else:
                one, two = nli.scores(atom.text, other), nli.scores(other, atom.text)
                against = max(one.get("contradiction", 0), two.get("contradiction", 0))
                entailed = (one.get("entailment", 0), two.get("entailment", 0))
                needed = max(entailed) if score >= SAME_FACT else min(entailed)
                same = against < CONTRADICTS and needed >= ENTAILS
            if same:
                best.atoms.append(atom)
                continue
        clusters.append(Cluster([atom]))
    return clusters


def _dispute(a: Atom, b: Atom, similarity: float) -> Dispute | None:
    return compare(Statement(a.text, a.language), Statement(b.text, b.language), similarity)


def conflicts_between(
    clusters: Sequence[Cluster], nli: EntailmentModel | None
) -> list[tuple[int, int, float, Dispute | None]]:
    out: list[tuple[int, int, float, Dispute | None]] = []
    for i, left in enumerate(clusters):
        for j in range(i + 1, len(clusters)):
            right = clusters[j]
            a, b = left.atoms[0], right.atoms[0]
            similarity = float(np.dot(a.vector, b.vector))
            if left.documents == right.documents:
                continue
            if found := _dispute(a, b, similarity):  # what code can compare comes first
                out.append((i, j, 1.0, found))
                continue
            if nli is None or similarity < MAYBE_SAME:
                continue
            score = min(
                nli.scores(a.text, b.text).get("contradiction", 0.0),
                nli.scores(b.text, a.text).get("contradiction", 0.0),
            )
            if score >= CONTRADICTS:
                out.append((i, j, round(score, 3), None))
    return out


def kind_of(cluster: Cluster, groups: int, sources: int) -> str:
    if len(cluster.sources) >= 2 and len(cluster.groups) >= min(2, groups):
        return "common"
    if len(cluster.groups) == 1 and groups >= 2:
        return "group_only"
    return "partial" if sources >= 2 else "group_only"


def check_headline(
    title: str, passages: Sequence[str], nli: EntailmentModel | None
) -> tuple[str, str]:
    body = [p for p in passages if p.strip() and p.strip() != title.strip()]
    if nli is None:
        return "unmeasured", "modèle NLI indisponible"
    if sum(map(len, body)) < MIN_BODY:
        return "unmeasured", "corps de l'article trop court ou non collecté"
    scores = [nli.scores(p, title) for p in body[:6]]
    entailed = max(s.get("entailment", 0.0) for s in scores)
    against = max(s.get("contradiction", 0.0) for s in scores)
    if entailed >= ENTAILS:
        return "supported", f"appuyé par le texte ({entailed:.2f})"
    if against >= CONTRADICTS:
        return "contradicted", f"contredit par un passage du texte ({against:.2f})"
    if entailed < 0.2:
        return "exaggerated", f"dit plus que le texte collecté ({entailed:.2f})"
    return "unmeasured", f"lecture incertaine ({entailed:.2f})"


def entity_tone(name: str, sentences: Iterable[tuple[str, str | None]]) -> tuple[float | None, int]:
    """Mean tone of the sentences naming the entity. The lexicon only reads French and English."""
    values = [
        tone_of(text).score
        for text, language in sentences
        if language in TONE_LANGUAGES and name.lower() in text.lower()
    ]
    return (round(sum(values) / len(values), 2), len(values)) if values else (None, 0)


# --- one event ------------------------------------------------------------------------------


def _signature(event: Event, rows: Sequence[tuple[Claim, Document, Source]]) -> str:
    parts = sorted(f"{c.id}:{d.id}:{s.ownership}:{s.country}:{s.language}" for c, d, s in rows)
    head = f"{VERSION}:{event.country_code}:{event.contradiction_count}"
    return hashlib.sha256("|".join([head, *parts]).encode()).hexdigest()


def cached_coverage(
    session: Session,
    event_id: uuid.UUID,
    embed: Callable[[list[str]], list[list[float]]],
    nli: EntailmentModel | None,
) -> CoverageReport | None:
    event = session.get(Event, event_id)
    if event is None:
        return None
    rows = _rows(session, event_id)
    mark = _signature(event, rows)
    stored = session.get(EventCoverage, event_id)
    if stored is not None and stored.signature == mark:
        return CoverageReport.model_validate(stored.payload)
    report = compute(session, event, rows, embed, nli)
    if nli is not None:  # a report made without the model is not kept as the reference
        session.merge(
            EventCoverage(
                event_id=event_id,
                signature=mark,
                payload=report.model_dump(mode="json"),
                computed_at=report.computed_at,
            )
        )
    return report


def _rows(session: Session, event_id: uuid.UUID) -> list[tuple[Claim, Document, Source]]:
    rows = session.execute(
        select(Claim, Document, Source)
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .where(Claim.event_id == event_id, Document.injection_suspected.is_(False))
        .order_by(Document.published_at.asc().nulls_last(), Claim.id)
    ).all()
    return [(c, d, s) for c, d, s in rows]


def compute(
    session: Session,
    event: Event,
    rows: Sequence[tuple[Claim, Document, Source]],
    embed: Callable[[list[str]], list[list[float]]],
    nli: EntailmentModel | None,
) -> CoverageReport:
    limits: list[str] = []
    documents = {d.id: (d, s) for _, d, s in rows}
    sources = {s.id: s for _, s in documents.values()}
    group = {s.id: group_for(s.ownership, s.country, event.country_code) for s in sources.values()}
    dims, base = _dimensions(session, event, documents, group)
    baseline = sum(base["ownership"].values())
    testable = len(documents) >= MIN_DOCUMENTS and baseline >= 50
    if not testable:
        limits.append(
            f"{len(documents)} document(s) : sous {MIN_DOCUMENTS}, l'absence d'un groupe ne "
            "prouve rien et aucun angle mort n'est annoncé."
        )
    unknown = [s.name for s in sources.values() if s.ownership is None]
    if unknown:
        limits.append(f"Propriétaire non renseigné : {', '.join(sorted(unknown)[:8])}.")

    atoms = _atoms(rows, group, embed)
    if len(atoms) == MAX_FACTS:
        limits.append(f"Comparaison limitée aux {MAX_FACTS} premières affirmations.")
    clusters = align(atoms, nli)
    if nli is None:
        limits.append("Modèle NLI indisponible : contradictions et titres non mesurés.")
    n_groups, n_sources = len(set(group.values())), len(sources)
    facts = [
        Fact(
            id=i,
            text=c.atoms[0].text,
            kind=kind_of(c, n_groups, n_sources),
            groups=sorted(c.groups),
            sources=sorted(c.sources),
            documents=sorted(c.documents),
        )
        for i, c in enumerate(clusters)
    ]
    if n_sources < 2:
        limits.append("Une seule source : aucune comparaison possible.")
    passages = _passages(session, list(documents))
    vocabulary, reason = _vocabulary(session, documents, group, passages)
    if reason:
        limits.append(reason)
    actors = _actors(session, documents, group, passages)
    if any(d.language not in TONE_LANGUAGES for d, _ in documents.values()):
        limits.append("Ton mesuré en français et en anglais seulement (lexique).")
    return CoverageReport(
        event_id=str(event.id),
        title=event.title,
        country_code=event.country_code,
        computed_at=datetime.now(UTC),
        documents=len(documents),
        baseline_documents=baseline,
        testable=testable,
        ownership=gauges(*dims["ownership"], base["ownership"], lambda k: LABELS.get(k, k)),
        countries=gauges(*dims["country"], base["country"], _plain),
        languages=gauges(*dims["language"], base["language"], _plain),
        sources=[
            CoverageSource(
                id=s.id,
                name=s.name,
                group=group[s.id],
                group_label=LABELS[group[s.id]],
                group_evidence=(s.profile.get("ownership") or {}).get("evidence"),
                country=s.country,
                language=s.language,
                documents=sum(o.id == s.id for _, o in documents.values()),
            )
            for s in sorted(sources.values(), key=lambda s: s.name)
        ],
        articles=_articles(documents, group, facts, passages, nli),
        facts=sorted(facts, key=lambda f: (f.kind != "common", -len(f.documents))),
        conflicts=_conflicts(session, event, clusters, sources, nli),
        actors=actors,
        vocabulary=vocabulary,
        limits=limits,
    )


def _plain(key: str) -> str:
    return "Non renseigné" if key == "unknown" else key


def _dimensions(
    session: Session,
    event: Event,
    documents: dict[uuid.UUID, tuple[Document, Source]],
    group: dict[str, str],
) -> tuple[dict[str, tuple[Counter[str], dict[str, set[str]]]], dict[str, Counter[str]]]:
    seen: dict[str, tuple[Counter[str], dict[str, set[str]]]] = {
        k: (Counter(), defaultdict(set)) for k in ("ownership", "country", "language")
    }
    for document, source in documents.values():
        for name, key in (
            ("ownership", group[source.id]),
            ("country", source.country or "unknown"),
            ("language", document.language or source.language or "unknown"),
        ):
            seen[name][0][key] += 1
            seen[name][1][key].add(source.id)
    since = datetime.now(UTC) - timedelta(days=BASELINE_DAYS)
    rows = session.execute(
        select(Source.ownership, Source.country, Document.language, func.count())
        .join(Document, Document.source_id == Source.id)
        .where(
            func.coalesce(Document.published_at, Document.collected_at) >= since,
            Source.source_kind.in_(("média", "agence", "officiel")),
        )
        .group_by(Source.ownership, Source.country, Document.language)
    ).all()
    usual: dict[str, Counter[str]] = {k: Counter() for k in seen}
    for ownership, country, language, n in rows:
        usual["ownership"][group_for(ownership, country, event.country_code)] += n
        usual["country"][country or "unknown"] += n
        usual["language"][language or "unknown"] += n
    return seen, usual


def _atoms(
    rows: Sequence[tuple[Claim, Document, Source]],
    group: dict[str, str],
    embed: Callable[[list[str]], list[list[float]]],
) -> list[Atom]:
    # One claim of each document in turn, so that a long article does not take every slot.
    queues: dict[uuid.UUID, list[tuple[str, Document, Source]]] = defaultdict(list)
    for claim, document, source in rows:
        for part in atomize(claim.text):
            if part.strip() and all(part != known for known, *_ in queues[document.id]):
                queues[document.id].append((part.strip(), document, source))
    chosen: list[tuple[str, Document, Source]] = []
    depth = 0
    while len(chosen) < MAX_FACTS and any(len(q) > depth for q in queues.values()):
        chosen.extend(q[depth] for q in queues.values() if len(q) > depth)
        depth += 1
    chosen = chosen[:MAX_FACTS]
    if not chosen:
        return []
    vectors = np.asarray(embed([text for text, *_ in chosen]), dtype=np.float32)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    return [
        Atom(text, str(d.id), s.id, group[s.id], vector, d.language)
        for (text, d, s), vector in zip(chosen, vectors, strict=True)
    ]


def _passages(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    out: dict[uuid.UUID, list[str]] = defaultdict(list)
    rows = session.execute(
        select(Chunk.document_id, Chunk.text)
        .where(Chunk.document_id.in_(ids), Chunk.injection_suspected.is_(False))
        .order_by(Chunk.document_id, Chunk.id)
    )
    for document_id, text in rows:
        out[document_id].append(text)
    return out


def _without_title(text: str, title: str) -> str:
    return text.replace(title, "", 1).strip(" .\n-–|") if title else text


def _articles(
    documents: dict[uuid.UUID, tuple[Document, Source]],
    group: dict[str, str],
    facts: list[Fact],
    passages: dict[uuid.UUID, list[str]],
    nli: EntailmentModel | None,
) -> list[Article]:
    """Up to three articles, as different as possible: group first, then language."""
    left = sorted(documents.values(), key=lambda row: -sum(map(len, passages.get(row[0].id, []))))
    chosen: list[tuple[Document, Source]] = []
    while left and len(chosen) < 3:
        groups = {group[s.id] for _, s in chosen}
        languages = {d.language for d, _ in chosen}
        known = {s.id for _, s in chosen}
        best = max(
            left,
            key=lambda row: (
                row[1].id not in known,
                group[row[1].id] not in groups,
                row[0].language not in languages,
            ),
        )
        if best[1].id in known:
            break
        chosen.append(best)
        left.remove(best)
    out = []
    for document, source in chosen:
        key = str(document.id)
        body = [_without_title(p, document.title) for p in passages.get(document.id, [])]
        label, note = check_headline(document.title, body, nli)
        carried = [f.id for f in facts if key in f.documents]
        out.append(
            Article(
                document_id=key,
                source_id=source.id,
                source_name=source.name,
                group=group[source.id],
                language=document.language,
                title=document.title,
                excerpt=" ".join(body)[:600],
                url=document.url,
                published_at=document.published_at,
                facts=carried,
                omits=[f.id for f in facts if f.kind == "common" and f.id not in carried],
                headline=label,
                headline_note=note,
            )
        )
    return out


def _conflicts(
    session: Session,
    event: Event,
    clusters: list[Cluster],
    sources: dict[str, Source],
    nli: EntailmentModel | None,
) -> list[Conflict]:
    out = [
        Conflict(
            left=i,
            right=j,
            left_text=clusters[i].atoms[0].text,
            right_text=clusters[j].atoms[0].text,
            left_source=sources[clusters[i].atoms[0].source_id].name,
            right_source=sources[clusters[j].atoms[0].source_id].name,
            score=score,
            kind=found.kind if found else "statement",
            reason=found.reason if found else "sens opposé",
        )
        for i, j, score, found in conflicts_between(clusters, nli)
    ]
    known = {frozenset((c.left_text, c.right_text)) for c in out}
    for row in session.scalars(select(Contradiction).where(Contradiction.event_id == event.id)):
        pair = []
        for claim_id in (row.claim_a_id, row.claim_b_id):
            found = session.execute(
                select(Claim.text, Source.name)
                .join(Document, Document.id == Claim.document_id)
                .join(Source, Source.id == Document.source_id)
                .where(Claim.id == claim_id)
            ).first()
            if found:
                pair.append(found)
        if len(pair) == 2 and frozenset((pair[0][0], pair[1][0])) not in known:
            out.append(
                Conflict(
                    left=None,
                    right=None,
                    left_text=pair[0][0],
                    right_text=pair[1][0],
                    left_source=pair[0][1],
                    right_source=pair[1][1],
                    score=row.score,
                    kind=row.kind,
                    reason=str((row.detail or {}).get("reason") or ""),
                )
            )
    return sorted(out, key=lambda c: -c.score)[:12]


def _actors(
    session: Session,
    documents: dict[uuid.UUID, tuple[Document, Source]],
    group: dict[str, str],
    passages: dict[uuid.UUID, list[str]],
) -> list[ActorTone]:
    rows = session.execute(
        select(Entity.id, Entity.name, Mention.text, Mention.document_id, func.count())
        .join(Mention, Mention.entity_id == Entity.id)
        .where(
            Mention.document_id.in_(list(documents)),
            Entity.entity_type.in_(("person", "organization", "armed_group")),
        )
        .group_by(Entity.id, Entity.name, Mention.text, Mention.document_id)
    ).all()
    counts: Counter[tuple[str, str, str]] = Counter()
    sentences: dict[tuple[str, str, str], dict[str, tuple[str, str | None]]] = defaultdict(dict)
    for entity_id, name, surface, document_id, n in rows:
        document, source = documents[document_id]
        key = (str(entity_id), name, group[source.id])
        counts[key] += n
        for text in passages.get(document_id, []):
            for sentence in re.split(r"(?<=[.!?؟])\s+", text):
                if surface.lower() in sentence.lower():
                    sentences[key][sentence] = (sentence, document.language)
    top: Counter[str] = Counter()
    for (entity, _, _), n in counts.items():
        top[entity] += n
    kept = {i for i, _ in top.most_common(8)}
    out = []
    for key, n in counts.most_common():
        if key[0] not in kept:
            continue
        values = [
            tone_of(text).score
            for text, language in sentences[key].values()
            if language in TONE_LANGUAGES
        ]
        out.append(
            ActorTone(
                entity_id=key[0],
                name=key[1],
                group=key[2],
                mentions=n,
                tone=round(sum(values) / len(values), 2) if values else None,
                measured=len(values),
            )
        )
    return out


def _vocabulary(
    session: Session,
    documents: dict[uuid.UUID, tuple[Document, Source]],
    group: dict[str, str],
    passages: dict[uuid.UUID, list[str]],
) -> tuple[list[Term], str | None]:
    """Groups are only compared inside one language: otherwise the language itself stands out."""
    by_language: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    for document, source in documents.values():
        text = " ".join([document.title, *passages.get(document.id, [])])
        by_language[document.language or "?"][group[source.id]].update(words(text))
    out: list[Term] = []
    since = datetime.now(UTC) - timedelta(days=BASELINE_DAYS)
    comparable = {k: v for k, v in by_language.items() if len(v) >= 2}
    for language, counts in comparable.items():
        background: Counter[str] = Counter()
        titles = session.scalars(
            select(Document.title)
            .where(Document.language == language, Document.collected_at >= since)
            .limit(3000)
        )
        for title in titles:
            background.update(words(title))
        for name, terms in distinctive(counts, background).items():
            out.extend(
                Term(group=name, language=language, word=w, z=z, count=n) for w, z, n in terms
            )
    if not comparable:
        return [], "Vocabulaire non comparé : aucun groupe ne partage une langue avec un autre."
    return out, None


# --- all events -----------------------------------------------------------------------------


class CoverageEvent(BaseModel):
    id: str
    title: str
    category: str
    country_code: str | None
    documents: int
    sources: int
    groups: list[str]
    languages: list[str]


class GroupStat(BaseModel):
    group: str
    label: str
    sources: int
    documents_30d: int
    languages: list[str]


class CoverageOverview(BaseModel):
    note: str = NOTE
    groups: list[GroupStat]
    events: list[CoverageEvent]


def overview(session: Session, limit: int = 40) -> CoverageOverview:
    since = datetime.now(UTC) - timedelta(days=BASELINE_DAYS)
    stats: dict[str, dict] = defaultdict(lambda: {"s": 0, "d": 0, "l": set()})
    published = func.coalesce(Document.published_at, Document.collected_at)
    rows = session.execute(
        select(Source.id, Source.ownership, Source.language, func.count(Document.id))
        .outerjoin(Document, (Document.source_id == Source.id) & (published >= since))
        .where(Source.status != "retired", Source.source_kind.in_(("média", "agence", "officiel")))
        .group_by(Source.id)
    )
    for _, ownership, language, n in rows:
        entry = stats[ownership or "unknown"]
        entry["s"] += 1
        entry["d"] += n
        if n and language:
            entry["l"].add(language)
    found: dict[uuid.UUID, dict] = {}
    listed = session.execute(
        select(Event, Document.id, Document.language, Source)
        .join(Claim, Claim.event_id == Event.id)
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .where(func.coalesce(Event.last_reported_at, Event.created_at) >= since)
        .group_by(Event.id, Document.id, Source.id)
    )
    for event, document_id, language, source in listed:
        entry = found.setdefault(
            event.id, {"e": event, "d": set(), "s": set(), "g": set(), "l": set()}
        )
        entry["d"].add(document_id)
        entry["s"].add(source.id)
        entry["g"].add(group_for(source.ownership, source.country, event.country_code))
        entry["l"].add(language or "?")
    ranked = sorted(found.values(), key=lambda v: (-len(v["s"]), -len(v["d"]), v["e"].title))
    return CoverageOverview(
        groups=[
            GroupStat(
                group=k,
                label=LABELS[k],
                sources=v["s"],
                documents_30d=v["d"],
                languages=sorted(v["l"]),
            )
            for k, v in sorted(stats.items(), key=lambda kv: -kv[1]["d"])
        ],
        events=[
            CoverageEvent(
                id=str(v["e"].id),
                title=v["e"].title,
                category=v["e"].category,
                country_code=v["e"].country_code,
                documents=len(v["d"]),
                sources=len(v["s"]),
                groups=sorted(v["g"]),
                languages=sorted(v["l"]),
            )
            for v in ranked[:limit]
        ],
    )

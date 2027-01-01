"""Incremental enrichment of stored documents (runs in batch on the host).

Per document, in order, each step guarded by a fingerprint so nothing is processed twice:
1. `entities`: GLiNER mentions -> places (gazetteer) or Wikidata-linked entities;
2. `claims`: LLM extraction (API records: deterministic claim, no LLM);
3. claims are attached to events (or create one), then independence, contradictions and
   graph edges are updated.
Documents flagged for injection never enter this pipeline (no claim, no relation).
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import Point
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session

from synoesis.analysis.admiralty import grade_claims
from synoesis.analysis.classifier import active_classifier, features
from synoesis.core.config import Settings
from synoesis.core.models import (
    CONFIRMATION_CHANGED,
    Chunk,
    Claim,
    Document,
    Entity,
    EpistemicStatus,
    Event,
    EventUpdate,
    Mention,
    ProcessingStep,
    Source,
)
from synoesis.enrich.claims import (
    PROMPT_VERSION,
    ChunkInput,
    ClaimExtractor,
    ExtractionResult,
    ValidClaim,
    extractor_of,
)
from synoesis.enrich.contradictions import detect
from synoesis.enrich.entity_merge import current
from synoesis.enrich.events import (
    ClaimFeatures,
    EventFeatures,
    best_event,
    confirmation_level,
    related_score,
)
from synoesis.enrich.extractive import METHOD, EntitySpan, extract
from synoesis.enrich.geocode import (
    PRECISION_RANK,
    Geocoder,
    GeoPoint,
    claim_place,
    country_point,
    near,
)
from synoesis.enrich.known_names import is_actor_name, shared_identity
from synoesis.enrich.linking import EntityLinker, LinkResult, NotKnownYetError
from synoesis.enrich.names import find_by_alias, find_by_transliteration
from synoesis.enrich.ner import PLACE_LABELS, NerModel
from synoesis.enrich.nli import NliModel
from synoesis.enrich.priority import watchlists
from synoesis.enrich.records import (
    CATEGORY,
    RECORD,
    already_recorded,
    record_category,
    remove_claims,
)
from synoesis.enrich.text import context_window, norm_name
from synoesis.graph.writer import Provenance, upsert_edge
from synoesis.ingest.core.sheet import NOT_EVIDENCE_KINDS, SOCIAL_KINDS
from synoesis.llm.budgets import Budget
from synoesis.llm.fake import guess_category
from synoesis.processing.embeddings import Embedder

log = logging.getLogger(__name__)
STEP_VERSION = {"entities": "e1", "claims": "c1"}
MAX_CHUNKS_FOR_CLAIMS = 3


def independence(session: Session, event: Event) -> None:
    """Counts of an event, from the claims its sources still make."""
    rows = session.execute(
        select(
            Document.origin_cluster_id,
            Document.source_id,
            Document.meta,
            Document.published_at,
            Source.kind,
        )
        .join(Claim, Claim.document_id == Document.id)
        .join(Source, Source.id == Document.source_id)
        .where(Claim.event_id == event.id, Claim.withdrawn_at.is_(None))
    ).all()
    # Posts confirm nothing: alone they are one unconfirmed origin, whatever their number.
    firm = [r for r in rows if r[4] not in SOCIAL_KINDS] or rows[:1]
    origins = len({r[0] for r in firm})
    publishers = len({str((r[2] or {}).get("publisher") or r[1]) for r in firm})
    dates = [r[3] for r in rows if r[3]]
    # Two articles of one publisher are not two independent origins.
    origins = min(origins, publishers)
    level = confirmation_level(origins, publishers)
    if level != event.confirmation_level:
        session.add(
            EventUpdate(
                event_id=event.id,
                kind=CONFIRMATION_CHANGED,
                detail={"from": event.confirmation_level, "to": level, "origins": origins},
            )
        )
    event.independent_origins, event.publishers_count = origins, publishers
    event.confirmation_level = level
    event.first_reported_at = min(dates) if dates else None
    event.last_reported_at = max(dates) if dates else None


def fingerprint(step: str, document: Document) -> str:
    return hashlib.sha256(f"{STEP_VERSION[step]}|{document.content_hash}".encode()).hexdigest()


def step_done(session: Session, document: Document, step: str) -> bool:
    row = session.get(ProcessingStep, (document.id, step))
    if row is None or row.fingerprint != fingerprint(step, document):
        return False
    return not refused_by_provider(row.detail)


def read_by_rules(session: Session, document: Document) -> bool:
    """Claims taken by the extractive method: a priority document may still go to the model."""
    row = session.get(ProcessingStep, (document.id, "claims"))
    return bool(row and str((row.detail or {}).get("method")).startswith("extractive-"))


def refused_by_provider(detail: dict[str, Any] | None) -> bool:
    """Until v0.4 a refused call closed the document for good. Such a mark means "not read
    yet": the document can be extracted again without deleting anything."""
    return str((detail or {}).get("rejected") or "").startswith("groq:")


def mark_step(session: Session, document: Document, step: str, **detail: Any) -> None:
    session.merge(
        ProcessingStep(
            document_id=document.id,
            step=step,
            fingerprint=fingerprint(step, document),
            done_at=datetime.now(UTC),
            detail=detail,
        )
    )


def eligible(query: Select[tuple[Document]]) -> Select[tuple[Document]]:
    """Distinct, non-suspect documents only (the canary never produces claims or edges)."""
    signal_sources = select(Source.id).where(Source.kind.in_(NOT_EVIDENCE_KINDS))
    return query.where(
        Document.duplicate_of.is_(None),
        Document.injection_suspected.is_(False),
        Document.source_id.not_in(signal_sources),
        Document.hold.is_(None),
        # The injection model reads the passages with the vectors: nothing goes on before it.
        ~exists().where(Chunk.document_id == Document.id, Chunk.embedding.is_(None)),
    )


def source_point(meta: dict[str, Any]) -> GeoPoint | None:
    """Coordinates given by structured sources (EMSC lat/lon, GeoJSON points)."""
    if isinstance(meta.get("lat"), int | float) and isinstance(meta.get("lon"), int | float):
        return GeoPoint("source coordinates", meta["lat"], meta["lon"], None, "point")
    for key in ("geometry", "last_geometry"):
        geom = meta.get(key)
        if isinstance(geom, dict) and geom.get("type") == "Point":
            lon, lat = geom["coordinates"][:2]
            return GeoPoint("source coordinates", float(lat), float(lon), None, "point")
    return None


def publisher_of(document: Document) -> str:
    return str(document.meta.get("publisher") or document.source_id)


@dataclass
class EnrichServices:
    settings: Settings
    ner: NerModel | None
    embedder: Embedder
    extractor: ClaimExtractor
    nli: NliModel | None
    linker: Callable[[Session], EntityLinker | None]
    geocoder: Callable[[Session], Geocoder]
    link_budget: Callable[[], bool] = lambda: True  # False when Wikidata quota is spent


@dataclass
class EnrichStats:
    documents: int = 0
    mentions: int = 0
    entities_linked: int = 0
    claims: int = 0
    claims_dropped: int = 0
    events_created: int = 0
    events_updated: int = 0
    contradictions: int = 0
    deferred: int = 0  # provider unavailable: still pending, not rejected
    cached: int = 0
    rejected: int = 0
    calls: int = 0  # extraction calls (one call may read several short documents)
    irrelevant: int = 0  # set aside before any call, with the reason on the step
    translations: int = 0
    errors: list[str] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)  # work per step, waits left out


class Enricher:
    def __init__(self, services: EnrichServices) -> None:
        self.s = services
        self.cfg = services.settings
        self._entities: dict[str, Entity] = {}
        # Same surface form and label -> same link decision for the whole run (no new
        # Wikidata search nor encoding for "Tebboune" in every article).
        self._link_memo: dict[str, LinkResult | None] = {}
        self._linking = True

    # --- step 1: entities ---------------------------------------------------------------

    def _entity(self, session: Session, key: str, name: str, etype: str, **extra: Any) -> Entity:
        entity = self._entities.get(key) or session.scalar(
            select(Entity).where(Entity.norm_key == key)
        )
        now = datetime.now(UTC)
        if entity is not None:
            entity = current(session, entity)
        if entity is None:
            entity = Entity(
                id=uuid.uuid4(),
                norm_key=key,
                name=name,
                entity_type=etype,
                aliases=[],
                mention_count=0,
                first_seen=now,
                meta={},
                **extra,
            )
            session.add(entity)
        if name != entity.name and name not in (entity.aliases or []):
            entity.aliases = [*(entity.aliases or []), name][:50]
        entity.mention_count = (entity.mention_count or 0) + 1
        entity.last_seen = now
        self._entities[key] = entity
        return entity

    def enrich_entities(self, session: Session, document: Document, stats: EnrichStats) -> None:
        self._entities.clear()  # ORM objects never cross sessions
        if self.s.ner is None or step_done(session, document, "entities"):
            return
        # Read again: its previous mentions leave the counters before the new ones come in.
        for entity_id, count in session.execute(
            select(Mention.entity_id, func.count())
            .where(Mention.document_id == document.id, Mention.entity_id.is_not(None))
            .group_by(Mention.entity_id)
        ).all():
            session.execute(
                update(Entity)
                .where(Entity.id == entity_id)
                .values(mention_count=func.greatest(0, Entity.mention_count - count))
            )
        session.execute(delete(Mention).where(Mention.document_id == document.id))
        linker = self.s.linker(session)
        geocoder = self.s.geocoder(session)
        language = document.language or "en"
        context = list(document.countries or [])
        for chunk in document.chunks:
            for span in self.s.ner.predict(chunk.text, self.cfg.ner_threshold):
                entity: Entity | None = None
                if span.label in PLACE_LABELS:
                    point = geocoder.resolve(span.text, context, span.label)
                    if point:
                        if point.country_code and point.country_code not in context:
                            context.append(point.country_code)
                        entity = self._entity(
                            session,
                            point.key,
                            point.name,
                            "place",
                            country_code=point.country_code,
                            geonames_id=point.geonameid,
                            geom=from_shape(Point(point.lon, point.lat), srid=4326),
                            description=point.precision,
                        )
                elif span.label != "event":
                    entity = self._link(
                        session,
                        linker,
                        span.text,
                        span.label,
                        chunk.text,
                        span.start,
                        span.end,
                        language,
                        stats,
                        context,
                    )
                session.add(
                    Mention(
                        document_id=document.id,
                        chunk_id=chunk.id,
                        entity_id=entity.id if entity else None,
                        text=span.text[:500],
                        label=span.label,
                        start=span.start,
                        end=span.end,
                        score=span.score,
                    )
                )
                stats.mentions += 1
        mark_step(session, document, "entities")

    def _link(
        self,
        session: Session,
        linker: EntityLinker | None,
        text: str,
        label: str,
        chunk_text: str,
        start: int,
        end: int,
        language: str,
        stats: EnrichStats,
        countries: Sequence[str] = (),
    ) -> Entity | None:
        if len(norm_name(text)) < 2 or not is_actor_name(text):
            return None
        if known_as := shared_identity(text, label):
            label, shown = known_as
            entity = self._entity(session, f"{label}:{norm_name(shown)}", shown, label)
            if text != entity.name and text not in (entity.aliases or []):
                entity.aliases = [*(entity.aliases or []), text][:50]
            return entity
        local_key = f"{label}:{norm_name(text)}"
        if local_key in self._entities:
            return self._entity(session, local_key, text, label)
        if local_key in self._link_memo:
            result = self._link_memo[local_key]
        else:
            known = find_by_alias(session, text, label) or find_by_transliteration(
                session, text, label
            )
            if known is not None:
                stats.entities_linked += known.wikidata_qid is not None
                self._entities[known.norm_key] = known
                entity = self._entity(session, known.norm_key, text, label)
                self._entities[local_key] = entity
                return entity
            result = None
            if linker is not None and self._linking and self.s.link_budget():
                try:
                    result = linker.link(
                        text, context_window(chunk_text, start, end), language, label, countries
                    )
                    self._link_memo[local_key] = result
                except NotKnownYetError:
                    self._link_memo[local_key] = None  # `link_queue` will ask
                except httpx.HTTPError as exc:
                    # Refused or unreachable: entities stay local and can be linked later.
                    log.warning("Wikidata unavailable, linking stopped for this run: %s", exc)
                    self._linking = False
        if result and result.qid:
            stats.entities_linked += 1
            entity = self._entity(
                session,
                f"wd:{result.qid}",
                result.name,
                label,
                wikidata_qid=result.qid,
                description=result.description,
                link_confidence=result.confidence,
            )
            self._entities[local_key] = entity  # same surface form -> same entity this run
            return entity
        return self._entity(
            session, local_key, text, label, link_confidence=result.confidence if result else None
        )

    # --- step 2: claims -------------------------------------------------------------------

    def _document_place(self, session: Session, document: Document) -> GeoPoint | None:
        point = source_point(document.meta or {})
        if point:
            return near(session, point, list(document.countries or []))
        places = session.scalars(
            select(Entity)
            .join(Mention, Mention.entity_id == Entity.id)
            .where(Mention.document_id == document.id, Entity.entity_type == "place")
        ).all()
        candidates = []
        for place in places:
            if place.geom is None:
                continue
            shape = to_shape(place.geom)
            candidates.append(
                GeoPoint(
                    place.name,
                    shape.y,
                    shape.x,
                    place.country_code,
                    place.description or "city",
                    place.geonames_id,
                )
            )
        if candidates:
            return max(candidates, key=lambda p: PRECISION_RANK.get(p.precision, 0))
        return country_point(document.countries[0]) if document.countries else None

    def claim_chunks(self, document: Document) -> list[ChunkInput]:
        return [ChunkInput(str(c.id), c.text) for c in document.chunks[:MAX_CHUNKS_FOR_CLAIMS]]

    def rule_claims(self, session: Session, document: Document) -> ExtractionResult:
        """Claims quoted from the text, without any model. Needs the entities of the document."""
        rows = session.scalars(select(Mention).where(Mention.document_id == document.id))
        spans = [EntitySpan(str(m.chunk_id), m.text, m.label, m.start, m.end) for m in rows]
        classifier = active_classifier(session, self.s.embedder.model_name)

        def judge(texts: list[str]) -> list[dict[str, float]]:
            if classifier is None:
                return [{} for _ in texts]
            table = classifier.probabilities(features(texts, self.s.embedder))
            return [dict(zip(classifier.classes, map(float, r), strict=True)) for r in table]

        return extract(
            document.title, document.language, self.claim_chunks(document), spans, judge=judge
        )

    def enrich_claims(
        self,
        session: Session,
        document: Document,
        stats: EnrichStats,
        tokens_left: int,
        extracted: ExtractionResult | None = None,
    ) -> list[Claim]:
        """`extracted` comes from a batched call; without it the document is read alone."""
        self._entities.clear()
        again = read_by_rules(session, document) and not (
            extracted is not None and extracted.model == METHOD
        )
        if step_done(session, document, "claims") and not again:
            return []
        record = record_category(session, document)
        if record or document.channel == "api":
            valid = [self._structured_claim(document, record)]
            model = RECORD if record else "structured"
        else:
            result = extracted
            if result is None:
                chunks = self.claim_chunks(document)
                budget = Budget(max_tokens=min(8000, tokens_left), max_calls=1, max_seconds=90)
                result = self.s.extractor.extract(session, document.title, chunks, budget)
            stats.cached += int(result.cached)
            stats.claims_dropped += len(result.dropped)
            if result.rejected:
                stats.rejected += 1
                mark_step(session, document, "claims", rejected=result.rejected)
                return []
            valid, model = result.claims, result.model
        claims = self._store_claims(session, document, valid, model)
        stats.claims += len(claims)
        mark_step(session, document, "claims", claims=len(claims), method=model)
        return claims

    def _structured_claim(self, document: Document, record: str | None) -> ValidClaim:
        from synoesis.enrich.claims import ExtractedClaim

        category = guess_category(f"{document.title} {document.meta}")
        return ValidClaim(
            ExtractedClaim(
                subject=document.title[:200],
                predicate="signalé par",
                object=document.source_id,
                place=None,
                quote=document.title[:400],
                chunk_id=str(document.chunks[0].id) if document.chunks else "",
                category=record or category,
            ),
            document.event_time,
            None,
        )

    def _store_claims(
        self, session: Session, document: Document, valid: list[ValidClaim], model: str
    ) -> list[Claim]:
        if not valid:
            return []
        # Claims withdrawn by the source stay: they are the memory of what it had said.
        old = session.scalars(
            select(Claim).where(Claim.document_id == document.id, Claim.withdrawn_at.is_(None))
        ).all()
        remove_claims(session, old)
        geocoder = self.s.geocoder(session)
        default_place = self._document_place(session, document)
        mentions = session.scalars(
            select(Mention).where(
                Mention.document_id == document.id, Mention.entity_id.is_not(None)
            )
        ).all()
        # Without a model nothing is reworded: the sentence of the source is the claim.
        texts = [
            v.claim.quote
            if model == METHOD
            else " ".join(p for p in (v.claim.subject, v.claim.predicate, v.claim.object) if p)
            for v in valid
        ]
        vectors = self.s.embedder.embed(texts)
        claims = []
        for item, text, vector in zip(valid, texts, vectors, strict=True):
            c = item.claim
            if c.place:
                point = geocoder.resolve(c.place, list(document.countries or []), "location")
            else:
                point = claim_place(text, default_place)
            point = point or default_place
            chunk_entities = {
                m.entity_id for m in mentions if m.entity_id and str(m.chunk_id) == c.chunk_id
            }
            claim = Claim(
                id=uuid.uuid4(),
                document_id=document.id,
                chunk_id=uuid.UUID(c.chunk_id) if c.chunk_id else None,
                subject=c.subject,
                predicate=c.predicate,
                object=c.object,
                text=text,
                quote=c.quote,
                category=c.category,
                language=document.language,
                place=c.place or (point.name if point else None),
                geom=from_shape(Point(point.lon, point.lat), srid=4326) if point else None,
                country_code=point.country_code if point else None,
                precision=point.precision if point else None,
                time_from=item.time_from or document.event_time or document.published_at,
                time_to=item.time_to,
                epistemic_status=EpistemicStatus.reported_claim,
                tainted=True,
                entity_ids=sorted(chunk_entities, key=str)
                or sorted({m.entity_id for m in mentions if m.entity_id}, key=str)[:12],
                embedding=vector,
                model=model,
                extractor=extractor_of(model),
                prompt_version=PROMPT_VERSION if extractor_of(model) == "llm" else None,
            )
            session.add(claim)
            claims.append(claim)
        session.flush()
        return claims

    # --- step 3: events, independence, contradictions, graph ------------------------------

    def _features(self, claim: Claim) -> ClaimFeatures:
        shape = to_shape(claim.geom) if claim.geom is not None else None
        return ClaimFeatures(
            category=claim.category or "other",
            time=claim.time_from or datetime.now(UTC),
            lat=shape.y if shape else None,
            lon=shape.x if shape else None,
            country_code=claim.country_code,
            entity_ids=frozenset(claim.entity_ids or ()),
            embedding=claim.embedding,
        )

    @staticmethod
    def event_features(event: Event) -> EventFeatures:
        shape = to_shape(event.geom) if event.geom is not None else None
        return EventFeatures(
            id=event.id,
            category=event.category,
            time_from=event.time_from,
            lat=shape.y if shape else None,
            lon=shape.x if shape else None,
            # A country supposed from the outlet must not keep a located claim out.
            country_code=None if event.precision == "media" else event.country_code,
            entity_ids=frozenset(event.entity_ids or ()),
            embedding=event.embedding,
        )

    def _candidates(self, session: Session, f: ClaimFeatures, window: timedelta) -> list[Event]:
        query = select(Event).where(Event.time_from.between(f.time - window, f.time + window))
        if f.country_code:
            query = query.where(
                (Event.country_code == f.country_code)
                | Event.country_code.is_(None)
                | (Event.precision == "media")
            )
        return list(session.scalars(query.order_by(Event.time_from.desc()).limit(60)))

    def attach(self, session: Session, claim: Claim, stats: EnrichStats) -> Event:
        window = timedelta(hours=self.cfg.event_window_hours)
        features = self._features(claim)
        candidates = self._candidates(session, features, window)
        other = already_recorded(session, claim, candidates)
        candidates = [e for e in candidates if e.id not in other]
        match = best_event(
            features,
            [self.event_features(e) for e in candidates],
            window,
            self.cfg.event_max_distance_km,
            self.cfg.event_match_threshold,
        )
        event = next((e for e in candidates if match and e.id == match.id), None)
        created = event is None
        if event is None:
            event = Event(
                id=uuid.uuid4(),
                category=claim.category or "other",
                title=(claim.quote or claim.text)[:200],
                description=claim.text,
                geom=claim.geom,
                place_name=claim.place,
                country_code=claim.country_code,
                precision=claim.precision,
                time_from=claim.time_from,
                time_to=claim.time_to,
                epistemic_status=EpistemicStatus.reported_claim,
                entity_ids=[],
                embedding=claim.embedding,
                independent_origins=0,
                publishers_count=0,
                confirmation_level="single_source",
                contradiction_count=0,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            session.add(event)
            # No ORM relationship links claims to events: flush so the FK target exists
            # before the claim (already pending) is updated.
            session.flush([event])
            session.add(
                EventUpdate(
                    event_id=event.id,
                    kind="created",
                    detail={"claim_id": str(claim.id), "document_id": str(claim.document_id)},
                )
            )
            stats.events_created += 1
        else:
            stats.events_updated += 1
            session.add(
                EventUpdate(
                    event_id=event.id,
                    kind="claim_attached",
                    detail={"claim_id": str(claim.id), "document_id": str(claim.document_id)},
                )
            )
            if PRECISION_RANK.get(claim.precision or "", 0) > PRECISION_RANK.get(
                event.precision or "", 0
            ):
                event.geom, event.precision = claim.geom, claim.precision
                event.place_name, event.country_code = claim.place, claim.country_code
            if claim.embedding and event.embedding and len(claim.embedding) == len(event.embedding):
                event.embedding = [
                    (a + b) / 2 for a, b in zip(event.embedding, claim.embedding, strict=True)
                ]
        claim.event_id = event.id
        new_entities = set(claim.entity_ids or ()) - set(event.entity_ids or ())
        event.entity_ids = [*(event.entity_ids or []), *sorted(new_entities, key=str)][:60]
        event.updated_at = datetime.now(UTC)
        session.flush()
        independence(session, event)
        stats.contradictions += self._contradictions(session, event, claim)
        session.flush()
        grade_claims(session, [event.id])
        self._edges(session, event, claim, new_entities, created)
        return event

    def _contradictions(self, session: Session, event: Event, claim: Claim) -> int:
        # Two catalogues give one earthquake two magnitudes: a measure, not a contradiction.
        if claim.model == RECORD:
            return 0
        return detect(session, event, claim, self.s.nli, self.cfg)

    def _edges(
        self,
        session: Session,
        event: Event,
        claim: Claim,
        new_entities: set[uuid.UUID],
        created: bool,
    ) -> None:
        project = self.cfg.graph_backend == "neo4j"
        prov = provenance_of(claim)
        entities = {
            e.id: e
            for e in session.scalars(select(Entity).where(Entity.id.in_(claim.entity_ids or [])))
        }
        valid_from = event.time_from
        for entity in entities.values():
            if entity.entity_type == "place":
                upsert_edge(
                    session,
                    "located_in",
                    ("event", event.id),
                    ("entity", entity.id),
                    claim_id=claim.id,
                    valid_from=valid_from,
                    project=project,
                    provenance=prov,
                )
            else:
                upsert_edge(
                    session,
                    "participant_in",
                    ("entity", entity.id),
                    ("event", event.id),
                    claim_id=claim.id,
                    valid_from=valid_from,
                    project=project,
                    provenance=prov,
                )
        actors = sorted((e for e in entities if entities[e].entity_type != "place"), key=str)
        for a, b in itertools.combinations(actors, 2):
            if a in new_entities or b in new_entities:  # once per (pair, event)
                upsert_edge(
                    session,
                    "co_mentioned",
                    ("entity", a),
                    ("entity", b),
                    valid_from=valid_from,
                    project=project,
                    provenance=prov,
                )
        self._claim_edge(session, claim, entities, project)
        if created:
            self._related_events(session, event, project)

    def _claim_edge(
        self, session: Session, claim: Claim, entities: dict[uuid.UUID, Entity], project: bool
    ) -> None:
        """Typed edge subject -> object when both resolve to entities of the claim."""
        if not (claim.subject and claim.object and claim.predicate):
            return
        prov = provenance_of(claim)
        by_name: dict[str, Entity] = {}
        for entity in entities.values():
            for name in (entity.name, *(entity.aliases or [])):
                by_name[norm_name(name)] = entity
        src = next((e for n, e in by_name.items() if n and n in norm_name(claim.subject)), None)
        dst = next((e for n, e in by_name.items() if n and n in norm_name(claim.object)), None)
        if src and dst and src.id != dst.id:
            predicate = norm_name(claim.predicate).replace(" ", "_")[:40] or "related"
            upsert_edge(
                session,
                "claim",
                ("entity", src.id),
                ("entity", dst.id),
                claim_id=claim.id,
                valid_from=claim.time_from,
                label=claim.predicate,
                project=project,
                provenance=prov,
                key_suffix=f":{predicate}",
            )

    def _related_events(self, session: Session, event: Event, project: bool) -> None:
        window = timedelta(days=7)
        features = self.event_features(event)
        if event.time_from is None:
            return
        nearby = session.scalars(
            select(Event)
            .where(
                Event.id != event.id,
                Event.time_from.between(event.time_from - window, event.time_from + window),
            )
            .limit(200)
        ).all()
        for other in nearby:
            score = related_score(
                features, self.event_features(other), window, self.cfg.event_max_distance_km
            )
            if score >= self.cfg.related_event_threshold:
                a, b = sorted((event.id, other.id), key=str)
                upsert_edge(
                    session,
                    "related_event",
                    ("event", a),
                    ("event", b),
                    weight=round(score, 3),
                    valid_from=event.time_from,
                    project=project,
                )


def provenance_of(claim: Claim) -> Provenance:
    return (claim.extractor, claim.model, claim.prompt_version)


FRESH = timedelta(hours=24)


def by_freshness(session: Session) -> tuple[Any, ...]:
    """Recent documents of a followed country or of an active source, then the other recent
    ones, then the older ones: an old backlog is read when nothing recent waits."""
    followed = {c for w in watchlists(session) for c in w.countries or []}
    moment = func.coalesce(Document.published_at, Document.collected_at)
    active = select(Source.id).where(Source.status == "active")
    wanted: ColumnElement[bool] = Document.source_id.in_(active)
    if followed:
        wanted = or_(wanted, Document.countries.overlap(sorted(followed)))
    fresh = moment >= datetime.now(UTC) - FRESH
    wanted = or_(wanted, Document.priority == 2)
    return (
        case(
            (and_(fresh, Document.priority == 2), -1), (and_(fresh, wanted), 0), (fresh, 1), else_=2
        ),
        Document.priority.desc(),
        moment.desc(),
    )


def entities_missing() -> Select[tuple[Document]]:
    done = select(ProcessingStep.document_id).where(ProcessingStep.step == "entities")
    return eligible(select(Document)).where(Document.id.not_in(done))


def pending_entities(session: Session, limit: int) -> list[Document]:
    return list(session.scalars(entities_missing().order_by(*by_freshness(session)).limit(limit)))


def pending_records(session: Session) -> list[Document]:
    """Dataset records: no model call, so neither quota nor age limit."""
    done = select(ProcessingStep.document_id).where(ProcessingStep.step == "claims")
    return list(
        session.scalars(
            eligible(select(Document))
            .join(Source, Source.id == Document.source_id)
            .where(Document.id.not_in(done), Source.kind.in_(CATEGORY))
            .order_by(Document.event_time)
        )
    )


def rules_missing() -> Select[tuple[Document]]:
    """Documents whose entities are known and that have no claim yet, or whose reading was
    refused by a provider; every language, no age limit: this costs no quota."""
    entities = select(ProcessingStep.document_id).where(ProcessingStep.step == "entities")
    closed = select(ProcessingStep.document_id).where(
        ProcessingStep.step == "claims",
        func.coalesce(ProcessingStep.detail["rejected"].astext, "").not_like("groq:%"),
    )
    return (
        eligible(select(Document))
        .join(Source, Source.id == Document.source_id)
        .where(
            Document.id.in_(entities),
            Document.id.not_in(closed),
            Document.channel.not_in(("api", "bulk")),
            Source.kind.not_in(CATEGORY),
        )
    )


def pending_rules(session: Session, limit: int) -> list[Document]:
    return list(session.scalars(rules_missing().order_by(*by_freshness(session)).limit(limit)))


def waiting(session: Session) -> dict[str, int]:
    """Documents that wait for each local step."""
    return {
        name: session.scalar(select(func.count()).select_from(query.subquery())) or 0
        for name, query in (("entities", entities_missing()), ("rules", rules_missing()))
    }

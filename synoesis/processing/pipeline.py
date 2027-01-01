"""Processing pipeline: RawItem -> sanitized, scanned, deduplicated Document + chunks.

`prepare` is pure (no I/O). `Processor.process` writes documents, chunks and outbox rows
in one transaction; the Weaviate projection is updated later by the outbox consumer.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from datasketch import MinHash
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from synoesis.core.changes import DOCUMENT_UPDATED, tell
from synoesis.core.geo import detect_countries
from synoesis.core.metrics import INJECTION_FLAGS
from synoesis.core.models import Chunk, Document, ProcessingStep
from synoesis.core.outbox import DOCUMENT_INDEXED, enqueue
from synoesis.enrich.names import arabic_variety
from synoesis.ingest.core.models import RawItem, SourceConfig
from synoesis.processing.chunking import VERSION as CHUNKER
from synoesis.processing.chunking import chunk_document
from synoesis.processing.dedup import (
    DedupIndex,
    content_hash,
    detect_wire_agency,
    make_minhash,
    minhash_from_bytes,
    minhash_to_bytes,
)
from synoesis.processing.embeddings import Embedder
from synoesis.processing.injection import (
    ROLE_TAG,
    InjectionDetector,
    InjectionVerdict,
    RegexDetector,
)
from synoesis.processing.language import detect_language
from synoesis.processing.normalize import canonical_url, to_utc
from synoesis.processing.revision import keep_version, replace_chunks, settle_claims, updated
from synoesis.processing.sanitize import sanitize

log = logging.getLogger(__name__)


@dataclass
class PreparedDocument:
    item: RawItem
    title: str
    summary: str | None
    text: str | None
    canonical_url: str
    language: str | None
    countries: list[str]
    content_hash: str
    wire_agency: str | None
    minhash: MinHash | None
    injection_suspected: bool
    injection_score: float
    injection_detector: str
    sanitize_report: dict[str, object]
    # Passages in document order, each with its own verdict (scanned once, here).
    chunks: list[tuple[str, InjectionVerdict]] = field(default_factory=list)

    @property
    def body(self) -> str:
        return self.text or self.summary or ""


@dataclass
class PipelineStats:
    fetched: int = 0
    new: int = 0
    duplicate: int = 0
    updated: int = 0
    suspected: int = 0
    left: int = 0  # articles over the cap of the source, taken at the next visit
    withdrawn: int = 0  # claims whose sentence left the article
    changed: set[uuid.UUID] = field(default_factory=set)
    document_ids: list[uuid.UUID] = field(default_factory=list)


def prepare(item: RawItem, source: SourceConfig, detector: InjectionDetector) -> PreparedDocument:
    title = sanitize(item.title)
    summary = sanitize(item.summary)
    text = sanitize(item.text)
    parts = (title, summary, text)
    hidden = [h for p in parts for h in p.hidden_payloads]
    visible = "\n".join(p.text for p in parts if p.text)
    body = text.text or summary.text
    chunks = [
        (chunk, detector.scan(chunk))
        for chunk in chunk_document(title.text[:1000] or item.url, body)
    ]
    # Hidden payloads never reach a passage, and a pattern may straddle two of them.
    verdicts = [v for _, v in chunks]
    verdicts.append(RegexDetector().scan("\n".join([visible, *hidden])))
    # HTML parsing drops unknown tags: a fake <system> element is only visible before it.
    if fake := ROLE_TAG.search("\n".join(filter(None, (item.title, item.summary, item.text)))):
        verdicts.append(InjectionVerdict(True, 0.7, "role_tag", [fake.group(0)]))
    if hidden:
        verdicts.append(detector.scan("\n".join(hidden)))
    worst = max(verdicts, key=lambda v: (v.suspected, v.score))
    suspected, score, detector_name = worst.suspected, worst.score, worst.detector
    if any(p.removed.get("unicode_tags") for p in parts):
        # Invisible tag characters have no legitimate use in news text.
        suspected, score, detector_name = True, max(score, 0.9), f"{detector_name}+unicode_tags"

    countries = [item.country] if item.country else []
    countries += [c for c in detect_countries(f"{title.text}\n{body}") if c not in countries]
    return PreparedDocument(
        item=item,
        title=title.text[:1000] or item.url,
        summary=summary.text or None,
        text=text.text or None,
        canonical_url=canonical_url(item.url),
        language=detect_language(f"{title.text}\n{body}", item.language or source.language),
        countries=countries[:5],
        content_hash=content_hash(title.text, body),
        wire_agency=detect_wire_agency(f"{title.text}\n{body}"),
        minhash=make_minhash(f"{title.text}\n{body}"),
        injection_suspected=suspected,
        injection_score=score,
        injection_detector=detector_name,
        sanitize_report={
            "removed": {k: v for p in parts for k, v in p.removed.items()},
            "hidden_payloads": [h[:300] for h in hidden][:5],
            "matches": list(dict.fromkeys(m for v in verdicts for m in v.matches))[:5],
        },
        chunks=chunks,
    )


RECHECK_AFTER_H = (6, 24)  # hours after publication


def first_recheck(
    p: PreparedDocument, published: datetime | None, now: datetime
) -> datetime | None:
    """Recent press articles are read again at their source; the other channels are not."""
    if p.item.channel not in RECHECKED or published is None or now - published > timedelta(days=1):
        return None
    return max(published + timedelta(hours=RECHECK_AFTER_H[0]), now + timedelta(hours=1))


RECHECKED = ("rss", "sitemap", "scrape")


def _with_variety(meta: dict[str, object], p: PreparedDocument) -> dict[str, object]:
    variety = arabic_variety(f"{p.title}\n{p.body}") if p.language == "ar" else None
    return {**meta, "arabic_variety": variety} if variety else meta


class Processor:
    """`defer`: nothing here loads a model. The passages wait without vector for the « embed »
    stage, which also asks the injection model; an article is searchable only after it."""

    def __init__(
        self, embedder: Embedder, detector: InjectionDetector, dedup: DedupIndex,
        defer: bool = False,
    ) -> None:  # fmt: skip
        self.embedder = embedder
        self.detector: InjectionDetector = RegexDetector() if defer else detector
        self.dedup = dedup
        self.defer = defer

    def process(
        self, session: Session, items: list[RawItem], source: SourceConfig,
        weigh: Callable[[PreparedDocument], int] | None = None, hold: str | None = None,
    ) -> PipelineStats:  # fmt: skip
        """`weigh` gives the priority of an article, `hold` why its analysis is put off."""
        added = len(self.dedup.added)
        try:
            return self._process(session, items, source, weigh, hold)
        except BaseException:
            # The database goes back: the index of near copies must not remember ghosts.
            self.dedup.forget_since(added)
            raise

    def _process(
        self, session: Session, items: list[RawItem], source: SourceConfig,
        weigh: Callable[[PreparedDocument], int] | None, hold: str | None,
    ) -> PipelineStats:  # fmt: skip
        stats = PipelineStats(fetched=len(items))
        to_embed: list[tuple[Chunk, str]] = []
        for item in items:
            prepared = prepare(item, source, self.detector)
            document = self._store(session, prepared, stats)
            if document is None:
                continue
            if weigh is not None:
                document.priority = weigh(prepared)
            if document.id not in stats.changed:
                document.hold = hold
            kept: dict[str, Chunk] = {}
            changed = document.id in stats.changed
            if changed:
                texts = [text for text, _ in prepared.chunks]
                kept, gone = replace_chunks(session, document, texts)
                updated(session, document, gone)
            for ordinal, (chunk_text, verdict) in enumerate(prepared.chunks):
                if old := kept.get(chunk_text):
                    old.ordinal = ordinal
                    old.injection_suspected = verdict.suspected
                    old.injection_score = verdict.score
                    continue
                chunk = Chunk(
                    id=uuid.uuid4(),
                    document_id=document.id,
                    ordinal=ordinal,
                    text=chunk_text,
                    char_count=len(chunk_text),
                    injection_suspected=verdict.suspected,
                    injection_score=verdict.score,
                    injection_detector=verdict.detector,
                    chunker_version=CHUNKER,
                )
                session.add(chunk)
                to_embed.append((chunk, chunk_text))
            if changed:
                session.flush()
                stats.withdrawn += settle_claims(session, document)
            stats.document_ids.append(document.id)
            if prepared.injection_suspected:
                stats.suspected += 1
                INJECTION_FLAGS.labels(prepared.injection_detector).inc()

        if self.defer:
            waiting = {chunk.document_id for chunk, _ in to_embed}
            for document_id in stats.document_ids:
                if document_id not in waiting:  # only fewer passages: nothing to compute
                    enqueue(session, "document", str(document_id), DOCUMENT_INDEXED)
            session.flush()
            return stats
        vectors = self.embedder.embed([text for _, text in to_embed])
        for (chunk, _), vector in zip(to_embed, vectors, strict=True):
            chunk.embedding = vector
            chunk.embedding_model = self.embedder.model_name
        for document_id in stats.document_ids:
            enqueue(session, "document", str(document_id), DOCUMENT_INDEXED)
        session.flush()
        return stats

    def _store(
        self, session: Session, p: PreparedDocument, stats: PipelineStats
    ) -> Document | None:
        """Insert or update the document. Returns it when its chunks must be (re)built."""
        now = datetime.now(UTC)
        item = p.item
        existing = session.scalars(
            select(Document).where(Document.canonical_url == p.canonical_url).limit(1)
        ).first()
        if existing is not None:
            if existing.content_hash == p.content_hash:
                stats.duplicate += 1
                if existing.retracted_at is not None:
                    # Gone for a while at its source, and back as it was: cited again.
                    self._restore(session, existing)
                return None
            # Same URL, new content: an update of the same document.
            keep_version(session, existing, p.title, p.body)
            existing.retracted_at = None  # published again
            existing.title, existing.summary, existing.text = p.title, p.summary, p.text
            existing.content_hash, existing.updated_at = p.content_hash, now
            existing.raw_ref, existing.raw_sha256 = item.raw_ref, item.sha256
            existing.connector_version = item.connector_version
            existing.injection_suspected = p.injection_suspected
            existing.injection_score = p.injection_score
            existing.injection_detector = p.injection_detector
            # What was read from the former text goes with it.
            existing.countries, existing.language = p.countries, p.language
            existing.wire_agency, existing.sanitize_report = p.wire_agency, p.sanitize_report
            existing.minhash = minhash_to_bytes(p.minhash) if p.minhash is not None else None
            existing.meta = _with_variety(
                {k: v for k, v in (existing.meta or {}).items() if k != "arabic_variety"}, p
            )
            stats.changed.add(existing.id)
            stats.updated += 1
            return existing

        document = Document(
            id=uuid.uuid4(),
            source_id=item.source_id,
            channel=item.channel,
            url=item.url,
            canonical_url=p.canonical_url,
            title=p.title,
            summary=p.summary,
            text=p.text,
            language=p.language,
            countries=p.countries,
            raw_ref=item.raw_ref,
            raw_sha256=item.sha256,
            connector_version=item.connector_version,
            content_hash=p.content_hash,
            content_policy=item.content_policy,
            robots_allowed=item.robots_allowed,
            event_time=to_utc(item.event_time),
            published_at=to_utc(item.published_at),
            collected_at=to_utc(item.collected_at) or now,
            updated_at=now,
            recheck_at=first_recheck(p, to_utc(item.published_at), now),
            injection_suspected=p.injection_suspected,
            injection_score=p.injection_score,
            injection_detector=p.injection_detector,
            sanitize_report=p.sanitize_report,
            wire_agency=p.wire_agency,
            minhash=minhash_to_bytes(p.minhash) if p.minhash is not None else None,
            meta=_with_variety(item.metadata, p),
        )
        exact = session.scalars(
            select(Document)
            .where(
                Document.content_hash == p.content_hash,
                # The copy of an article its publisher took down stands by itself.
                Document.retracted_at.is_(None),
                Document.duplicate_of.is_(None),
            )
            .limit(1)
        ).first()
        if exact is not None:
            # Same content under another URL: keep it for provenance, do not index twice.
            document.duplicate_of = exact.id
            document.origin_cluster_id = exact.origin_cluster_id
            session.add(document)
            stats.duplicate += 1
            return None

        match = self.dedup.match(p.minhash, p.wire_agency) if p.minhash is not None else None
        document.origin_cluster_id = match.origin_cluster_id if match else document.id
        if match:
            document.meta = {
                **document.meta,
                "origin_match": {
                    "document_id": str(match.document_id),
                    "similarity": round(match.similarity, 3),
                    "reason": match.reason,
                },
            }
        session.add(document)
        if p.minhash is not None:
            self.dedup.add(document.id, document.origin_cluster_id, p.minhash, p.wire_agency)
        stats.new += 1
        return document

    @staticmethod
    def _restore(session: Session, document: Document) -> None:
        """Published again: back in the index, and read again since its claims were withdrawn."""
        document.retracted_at = None
        document.meta = {k: v for k, v in (document.meta or {}).items() if k != "retracted"}
        session.execute(
            delete(ProcessingStep).where(
                ProcessingStep.document_id == document.id, ProcessingStep.step == "claims"
            )
        )
        enqueue(session, "document", str(document.id), DOCUMENT_INDEXED, {"reason": "restored"})
        tell(session, DOCUMENT_UPDATED, document.id, {})


def load_dedup_index(session: Session, index: DedupIndex, lookback_days: int) -> DedupIndex:
    since = datetime.now(UTC) - timedelta(days=lookback_days)
    rows = session.execute(
        select(
            Document.id, Document.origin_cluster_id, Document.minhash, Document.wire_agency
        ).where(
            Document.minhash.is_not(None),
            Document.collected_at >= since,
            Document.duplicate_of.is_(None),
        )
    ).all()
    for doc_id, cluster_id, data, agency in rows:
        assert data is not None
        index.add(doc_id, cluster_id, minhash_from_bytes(data), agency)
    log.info("dedup index warmed with %d documents", len(index))
    return index


def reembed_stale(session: Session, embedder: Embedder, batch_size: int = 64) -> int:
    """Re-encode one batch of chunks whose vector comes from another model, and requeue
    their documents for projection. Returns the number of chunks updated (0 when done)."""
    chunks = list(
        session.scalars(
            select(Chunk)
            .where(Chunk.embedding_model.is_distinct_from(embedder.model_name))
            .order_by(Chunk.id)
            .limit(batch_size)
        )
    )
    vectors = embedder.embed([c.text for c in chunks])
    for chunk, vector in zip(chunks, vectors, strict=True):
        chunk.embedding, chunk.embedding_model = vector, embedder.model_name
    for document_id in {str(c.document_id) for c in chunks}:
        enqueue(session, "document", document_id, DOCUMENT_INDEXED, {"reason": "reembed"})
    session.flush()
    return len(chunks)

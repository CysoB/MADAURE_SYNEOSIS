"""Compare the texts collected for one event. No outlet is assigned a political line."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.analysis.reading import tone_of
from synoesis.core.models import Claim, Contradiction, Document, Entity, Event, Source

WORD = re.compile(r"[A-Za-zÀ-ÿ]{4,}")
CONTEST = re.compile(r"\b(dément|dement|deny|denies|conteste|faux|false|misleading)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text or "") if part.strip()]


def compare_event(session: Session, event_id: uuid.UUID) -> dict | None:
    event = session.get(Event, event_id)
    if event is None:
        return None
    rows = session.execute(
        select(Claim, Document, Source)
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .where(Claim.event_id == event_id)
        .order_by(Document.published_at.asc())
    ).all()
    names = []
    if event.entity_ids:
        names = [
            row.name
            for row in session.scalars(select(Entity).where(Entity.id.in_(event.entity_ids)))
        ]
    by_source: dict[str, dict] = {}
    passages = []
    vocab: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for claim, document, source in rows:
        bucket = by_source.setdefault(
            source.id,
            {
                "source_id": source.id,
                "source_name": source.name,
                "language": document.language,
                "texts": [],
                "quotes": [],
                "tone": "neutral",
            },
        )
        bucket["texts"].append(claim.text or "")
        if claim.quote:
            bucket["quotes"].append(claim.quote[:280])
        for word in WORD.findall(claim.text or ""):
            vocab[source.id][word.lower()] += 1
        passages.append(
            {
                "claim_id": str(claim.id),
                "document_id": str(document.id),
                "source_id": source.id,
                "source_name": source.name,
                "published_at": document.published_at.isoformat()
                if document.published_at
                else None,
                "text": claim.text,
                "quote": claim.quote,
                "url": document.url,
                "title": document.title,
            }
        )
    sources = []
    for source_id, bucket in by_source.items():
        tone = tone_of(" ".join(bucket["texts"]))
        sources.append(
            {
                "source_id": source_id,
                "source_name": bucket["source_name"],
                "language": bucket["language"],
                "tone": tone.label,
                "score": round(tone.score, 3),
                "claims": len(bucket["texts"]),
                "quotes": bucket["quotes"][:4],
            }
        )
    shared_facts = []
    if len(by_source) >= 2:
        for name in names:
            holders = [
                source_id
                for source_id, bucket in by_source.items()
                if any(name.lower() in text.lower() for text in bucket["texts"])
            ]
            if len(holders) >= 2:
                shared_facts.append({"fact": name, "sources": holders})
    framing = []
    for name in names:
        for source_id, bucket in by_source.items():
            hits = [
                sentence
                for text in bucket["texts"]
                for sentence in _sentences(text)
                if name.lower() in sentence.lower()
            ]
            if not hits:
                continue
            tone = tone_of(" ".join(hits))
            if tone.label == "neutral":
                continue
            framing.append(
                {
                    "entity": name,
                    "source_id": source_id,
                    "reading": "critiquée dans le texte"
                    if tone.label == "negative"
                    else "valorisée dans le texte",
                    "tone": tone.label,
                    "passage": hits[0][:240],
                }
            )
    contested = []
    for item in session.scalars(select(Contradiction).where(Contradiction.event_id == event_id)):
        contested.append(
            {"kind": "contradiction", "claim_ids": [str(item.claim_a_id), str(item.claim_b_id)]}
        )
    for passage in passages:
        if CONTEST.search(passage["text"] or ""):
            contested.append(
                {
                    "kind": "contestation",
                    "source_id": passage["source_id"],
                    "passage": (passage["text"] or "")[:240],
                    "claim_id": passage["claim_id"],
                }
            )
    distinctive = []
    for source_id, counts in vocab.items():
        others = defaultdict(int)
        for other_id, other_counts in vocab.items():
            if other_id == source_id:
                continue
            for word, count in other_counts.items():
                others[word] += count
        ranked = sorted(
            ((word, count) for word, count in counts.items() if count >= 2 and others[word] == 0),
            key=lambda item: item[1],
            reverse=True,
        )[:8]
        if ranked:
            distinctive.append({"source_id": source_id, "words": [word for word, _count in ranked]})
    evolution = []
    for passage in passages:
        day = (passage["published_at"] or "")[:10]
        if not day:
            continue
        evolution.append(
            {
                "day": day,
                "source_id": passage["source_id"],
                "tone": tone_of(passage["text"] or "").label,
            }
        )
    return {
        "event_id": str(event.id),
        "title": event.title,
        "note": "La comparaison porte sur les textes collectés. Elle n'attribue aucune "
        "orientation politique aux médias.",
        "sources": sources,
        "shared_facts": shared_facts[:12],
        "framing": framing[:16],
        "contested": contested[:12],
        "vocabulary": distinctive,
        "evolution": evolution[:40],
        "passages": passages[:30],
        "divergent_tones": len({row["tone"] for row in sources}) > 1,
    }

"""Translation of a document beside its original, by the local models only.

The original is the reference: it is never replaced, and citations keep pointing to it.
"""

from __future__ import annotations

import threading
from typing import Any

from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import Document
from synoesis.processing.mt import base, route
from synoesis.processing.translation import Rendering, TranslationService

MAX_PARAGRAPHS = 60
_one_at_a_time = threading.Lock()


class NotCovered(ValueError):
    """No local model translates this language."""


def cached_translation(document: Document, lang: str) -> dict[str, Any] | None:
    if base(document.language) == lang:
        return {"title": document.title, "summary": document.summary or "", "translated": False}
    cached = ((document.meta or {}).get("translations") or {}).get(lang)
    if isinstance(cached, dict) and cached.get("title"):
        return {**cached, "summary": str(cached.get("summary") or ""), "translated": True}
    return None


def paragraphs(document: Document) -> list[str]:
    """What the base holds of the text: whole or excerpt, as the rights of the source allow."""
    return [c.text for c in document.chunks[:MAX_PARAGRAPHS] if c.text.strip()]


def ensure_translation(
    session: Session, document: Document, settings: Settings, lang: str = "fr", full: bool = False
) -> dict[str, Any]:
    from synoesis.enrich.tasks import lead_of, store_document
    from synoesis.processing.embeddings import embedder_from_settings

    ready = cached_translation(document, lang)
    if ready is not None and not (full and ready["translated"]):
        return ready
    if route(document.language, lang) is None:
        raise NotCovered(document.language or "?")
    lead = lead_of(document, settings.translate_sentences)
    body = paragraphs(document) if full else []
    # The models are loaded for this request and given back: a gigabyte is not kept idle.
    with _one_at_a_time:
        service = TranslationService(settings, embedder=embedder_from_settings(settings))
        try:
            found = service.translate(
                session, [t for t in (document.title, lead, *body) if t], document.language, lang
            )
        finally:
            service.close()
    if ready is None:
        store_document(document, lang, found[document.title], found.get(lead))
        ready = cached_translation(document, lang)
    assert ready is not None
    if full:
        ready = {**ready, "paragraphs": [_paragraph(t, found.get(t)) for t in body]}
    return ready


def _paragraph(original: str, found: Rendering | None) -> dict[str, Any]:
    return {
        "original": original,
        "text": found.text if found else None,
        "status": found.status if found else "missing",
        "missing": found.missing if found else [],
    }

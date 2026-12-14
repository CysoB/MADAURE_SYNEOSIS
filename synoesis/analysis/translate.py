"""Translate a title and summary beside the original. The stored title is never replaced.

French and English are the interface languages. Japanese, Chinese and Korean sources are
detected from `document.language` and translated into the requested interface language.
A cached entry for the same language is reused.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.config import Settings
from synoesis.core.models import Document
from synoesis.llm.budgets import Budget, BudgetExceeded
from synoesis.llm.provider import LLMError, build_provider
from synoesis.llm.usage import sql_recorder

_TARGETS = {"fr": "French", "en": "English"}


class Rendered(BaseModel):
    title: str = Field(max_length=400)
    summary: str = Field(max_length=1200)


def cached_translation(document: Document, lang: str) -> dict | None:
    if (document.language or "").lower().startswith(lang):
        return {
            "title": document.title,
            "summary": document.summary or "",
            "translated": False,
        }
    cached = ((document.meta or {}).get("translations") or {}).get(lang)
    if isinstance(cached, dict) and cached.get("title"):
        return {
            "title": str(cached["title"]),
            "summary": str(cached.get("summary") or ""),
            "translated": True,
        }
    return None


def ensure_translation(session: Session, document: Document, settings: Settings, lang: str = "fr") -> dict:
    ready = cached_translation(document, lang)
    if ready is not None:
        return ready
    provider = build_provider(settings, sql_recorder())
    budget = Budget(max_tokens=1500, max_calls=2, max_seconds=25)
    result = provider.generate(
        "Translate the news title and summary into the requested language. "
        "Do not add facts. Keep names of people and places. Return only the translation.",
        f"Language: {_TARGETS.get(lang, lang)}\nTitle: {document.title}\nSummary: {document.summary or ''}",
        Rendered,
        "light",
        budget,
        purpose="translate",
    )
    meta = dict(document.meta or {})
    translations = dict(meta.get("translations") or {})
    translations[lang] = {
        "title": result.output.title,
        "summary": result.output.summary,
        "model": result.model,
        "at": datetime.now(UTC).isoformat(),
    }
    meta["translations"] = translations
    document.meta = meta
    flag_modified(document, "meta")
    return {"title": result.output.title, "summary": result.output.summary, "translated": True}


__all__ = ["BudgetExceeded", "LLMError", "cached_translation", "ensure_translation"]

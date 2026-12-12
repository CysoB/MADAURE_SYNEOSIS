"""Language detection (lingua), restricted to the languages SYNOESIS ingests."""

from __future__ import annotations

from functools import lru_cache

from lingua import Language, LanguageDetector, LanguageDetectorBuilder

_LANGUAGES = [
    Language.FRENCH,
    Language.ENGLISH,
    Language.JAPANESE,
    Language.ARABIC,
    Language.SPANISH,
    Language.GERMAN,
    Language.PORTUGUESE,
    Language.ITALIAN,
    Language.RUSSIAN,
    Language.CHINESE,
]


@lru_cache(maxsize=1)
def _detector() -> LanguageDetector:
    return (
        LanguageDetectorBuilder.from_languages(*_LANGUAGES)
        .with_low_accuracy_mode()
        .with_minimum_relative_distance(0.1)
        .build()
    )


def detect_language(text: str, fallback: str | None) -> str | None:
    """ISO 639-1 code of `text`, or `fallback` for short or ambiguous text."""
    sample = text[:2000]
    if len(sample.strip()) < 20:
        return fallback
    language = _detector().detect_language_of(sample)
    if language is None:
        return fallback
    return language.iso_code_639_1.name.lower()

"""Name normalization shared by entity keys, the gazetteer and matching."""

from __future__ import annotations

import re
import unicodedata

_PUNCT = re.compile(r"[\s\-‐-―_'’`´.,;:()\[\]\"«»]+")


def norm_name(text: str) -> str:
    """Lowercase, strip accents and punctuation, collapse spaces ("Al-Qaïda" -> "al qaida")."""
    decomposed = unicodedata.normalize("NFKD", text.strip().lower())
    folded = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _PUNCT.sub(" ", folded).strip()[:200]


def context_window(text: str, start: int, end: int, radius: int = 200) -> str:
    return text[max(0, start - radius) : min(len(text), end + radius)]

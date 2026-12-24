"""Arabic normalization shared by search, routing and name matching.

One spelling per word: hamza carried by alef dropped, ta marbuta as ha, alif maqsura as ya,
no tatweel, no diacritics, Western digits. Applied to both the index and the question."""

from __future__ import annotations

import re

LETTERS = "\u0621-\u063a\u0641-\u064a\u0671-\u06d3"
_MARKS = re.compile("[\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06ed]")
_FOLD = str.maketrans(
    {
        **dict.fromkeys("أإآٱ", "ا"),
        "ى": "ي",
        "ی": "ي",
        "ک": "ك",
        "ة": "ه",
        **{chr(0x0660 + n): str(n) for n in range(10)},
        **{chr(0x06F0 + n): str(n) for n in range(10)},
    }
)
_ARABIC = re.compile(f"[{LETTERS}]")


def has_arabic(text: str) -> bool:
    return bool(_ARABIC.search(text))


def normalize_arabic(text: str) -> str:
    return _MARKS.sub("", text).translate(_FOLD) if has_arabic(text) else text


# Attached particles: "and", "then", "in/by", "as", "for", and the article.
_PREFIX = re.compile(rf"\b(?:[وف]?(?:[بك]?ال|لل))(?=[{LETTERS}]{{3,}})")


def search_text(text: str) -> str:
    """Form given to BM25: normalized, article and attached particles removed."""
    return _PREFIX.sub("", normalize_arabic(text)) if has_arabic(text) else ""

"""Query expansion for multilingual search. Aliases are equivalents, not loose neighbours."""

from __future__ import annotations

import re

GROUPS = [
    {"séisme", "seisme", "earthquake", "quake", "tremblement", "secousse", "地震"},
    {"mali", "malien", "malienne", "maliens"},
    {"inondation", "flood", "洪水"},
    {"élection", "election", "vote", "選挙"},
]


def fold(text: str) -> str:
    return text.casefold().strip()


def expand(query: str) -> list[str]:
    folded = fold(query)
    terms = [query]
    for group in GROUPS:
        if folded in {fold(item) for item in group} or any(fold(item) == folded for item in group):
            terms.extend(sorted(group))
            break
    seen: list[str] = []
    for term in terms:
        if term and term not in seen:
            seen.append(term)
    return seen


def mentions(query: str, text: str) -> bool:
    """True when the text contains the query or a listed equivalent as a whole word."""
    blob = text or ""
    for term in expand(query):
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", blob, re.I):
            return True
        if any("\u4e00" <= char <= "\u9fff" for char in term) and term in blob:
            return True
    return False

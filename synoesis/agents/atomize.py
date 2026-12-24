"""Splits a compound claim into atomic ones before the NLI check.

A cross-encoder that reads "A happened and B is planned" against a text that only states A
often answers "entailment": the invented half goes through. Each part is therefore checked
alone and the claim takes the verdict of its weakest part.

Rules only (French, English, Arabic), deliberately shy: a cut needs a verb on both sides,
so "the minister of Defence and of Justice resigned" stays whole. An over-cautious cut can
only make a verdict weaker, never stronger."""

from __future__ import annotations

import re

MAX_PARTS = 5
MIN_WORDS = 3

_SENTENCE = re.compile(r"(?<=[.!?؟])\s+(?=\S)|\s*[;؛]\s*")
_JOIN = re.compile(
    r",?\s+(?:et|and|ainsi que|as well as|tandis que|while|mais|but|puis|then)\s+|[،,]\s+و\s?",
    re.I,
)
_THAT = re.compile(r"\s(?:que|qu['’]|that)\s?", re.I)
_ARABIC = re.compile("[؀-ۿ]")
_TOKEN = re.compile(r"[\w'’.-]+", re.U)

_VERBS = frozenset(
    [
        "a",
        "ont",
        "est",
        "sont",
        "était",
        "étaient",
        "sera",
        "seront",
        "fut",
        "furent",
        "va",
        "vont",
        "peut",
        "peuvent",
        "doit",
        "doivent",
        "fait",
        "font",
        "dit",
        "disent",
        "veut",
        "veulent",
        "prend",
        "met",
        "reste",
        "devient",
        "tient",
        "demande",
        "annonce",
        "prévoit",
        "indique",
        "affirme",
        "accuse",
        "appelle",
        "vise",
        "compte",
        "prépare",
        "envisage",
        "lance",
        "poursuit",
        "craint",
        "is",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "will",
        "would",
        "can",
        "could",
        "may",
        "might",
        "must",
        "does",
        "did",
        "says",
        "said",
        "plans",
        "keep",
        "keeps",
        "kept",
        "remain",
        "want",
        "demand",
        "plan",
        "remains",
        "wants",
        "calls",
        "expects",
        "shows",
        "fears",
        "warns",
        "demands",
        "seeks",
        "aims",
        "threatens",
        "began",
        "became",
        "took",
        "made",
        "went",
        "rose",
        "fell",
        "won",
        "lost",
        "held",
        "met",
        "left",
        "kept",
        "told",
        "led",
        "sent",
        "struck",
        "hit",
        "grew",
    ]
)
_NOT_VERBS = frozenset(
    [
        "president",
        "président",
        "récent",
        "recent",
        "accident",
        "incident",
        "continent",
        "urgent",
        "argent",
        "client",
        "agent",
        "talent",
        "patent",
        "parent",
        "différent",
        "present",
        "présent",
        "content",
        "cent",
        "vent",
        "dent",
        "souvent",
        "need",
        "speed",
        "united",
        "red",
        "hundred",
        "seed",
        "indeed",
        "ahead",
        "sacred",
        "extrait",
        "fait",
        "portrait",
        "retrait",
        "trait",
        "lait",
        "opéra",
        "camera",
        "caméra",
    ]
)
# Regular endings: French future, imperfect and 3rd person plural, English preterite.
_ENDING = re.compile(r"(?:era|eront|ira|iront|dra|dront|ait|aient|(?<!m)ent|ed)$")
_REFLEXIVE = frozenset({"ne", "se", "n", "s", "y", "en", "also", "also,", "aussi"})


def _is_verb(token: str) -> bool:
    word = token.casefold().strip(".'’-")
    word = re.sub(r"^(?:n|s|l|d|qu|j)['’]", "", word)
    if word in _VERBS:
        return True
    return len(word) >= 5 and word not in _NOT_VERBS and bool(_ENDING.search(word))


def _first_verb(tokens: list[str]) -> int | None:
    return next((i for i, token in enumerate(tokens) if _is_verb(token)), None)


def _subject(part: str) -> str:
    """Words before the first verb of a clause (its subject, when it is not elliptical)."""
    tokens = list(_TOKEN.finditer(part))
    index = _first_verb([t.group() for t in tokens])
    if not index:
        return ""
    if tokens[index - 1].group().casefold() in _REFLEXIVE:
        index -= 1
    return part[: tokens[index].start()].strip() if index else ""


def _clauses(sentence: str) -> list[str]:
    """Coordinated clauses of one sentence; an elliptical clause gets the subject back."""
    parts: list[str] = []
    start = 0
    for match in _JOIN.finditer(sentence):
        left, right = sentence[start : match.start()].strip(), sentence[match.end() :].strip()
        if len(left.split()) < 2 or len(right.split()) < MIN_WORDS:
            continue
        if _ARABIC.search(sentence):  # verb-first language: ", و" opens a new clause
            parts.append(left)
            start = match.end()
            continue
        right_tokens = _TOKEN.findall(right)
        next_join = _JOIN.search(right)
        head = _TOKEN.findall(right[: next_join.start()]) if next_join else right_tokens
        # "said that France and Germany were ready": the verb must follow the last "that".
        own = _TOKEN.findall(_THAT.split(left)[-1])
        if _first_verb(own) is None or _first_verb(head) is None:
            continue
        if right_tokens[0].casefold().endswith("ing"):  # "while avoiding...": same clause
            continue
        parts.append(left)
        start = match.end()
    parts.append(sentence[start:].strip())
    subject = _subject(parts[0])
    out = [parts[0]]
    for part in parts[1:]:
        tokens = _TOKEN.findall(part)
        first = next((t for t in tokens if t.casefold() not in _REFLEXIVE), "")
        elliptical = bool(subject) and _is_verb(first)
        out.append(f"{subject} {part}" if elliptical else part)
    return out


# "visited Paris, Rome and Berlin": one claim per named item.
_NAMED = r"[A-ZÀ-Þ][\w'’-]*(?:\s+[A-ZÀ-Þ][\w'’-]*){0,2}"
_LIST = re.compile(
    rf"^(?P<head>.+?\s)(?P<items>{_NAMED}(?:,\s+{_NAMED})+\s*,?\s+(?:et|and)\s+{_NAMED})\s*[.!]?$"
)


def _enumeration(clause: str) -> list[str]:
    match = _LIST.match(clause)
    if match is None or _first_verb(_TOKEN.findall(match["head"])) is None:
        return [clause]
    items = [i.strip() for i in re.split(r",\s+(?:et\s+|and\s+)?|\s+(?:et|and)\s+", match["items"])]
    return [match["head"] + item for item in items if item]


def atomize(text: str) -> list[str]:
    """Atomic claims of `text` (the text itself when nothing can be split safely)."""
    parts: list[str] = []
    for sentence in _SENTENCE.split(text.strip()):
        if sentence and sentence.strip(" ."):
            for clause in _clauses(sentence.strip()):
                parts.extend(_enumeration(clause))
    # Too many parts: checking the whole is safer than dropping some of them.
    return parts if 1 < len(parts) <= MAX_PARTS else [text]

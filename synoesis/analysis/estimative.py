"""Estimative language: the only place where a probability becomes words.

The model never picks a term. `enforce_terms` rewrites every probabilistic term of a
generated text with the one the issued probability allows, or with a neutral wording when
no probability was issued."""

from __future__ import annotations

import re

SCALE: tuple[tuple[float, str], ...] = (
    (0.05, "presque impossible"),
    (0.20, "très improbable"),
    (0.45, "improbable"),
    (0.55, "à peu près aussi probable qu'improbable"),
    (0.80, "probable"),
    (0.95, "très probable"),
    (1.01, "presque certain"),
)
NO_PROBABILITY = "possible, sans probabilité établie"


def term(probability: float) -> str:
    """Upper bounds are exclusive: 0.20 is "improbable", 0.55 is "probable"."""
    if not 0.0 <= probability <= 1.0:
        raise ValueError(f"not a probability: {probability}")
    return next(label for bound, label in SCALE if probability < bound)


def band_term(low: float | None, high: float | None) -> str | None:
    """Term of a band (its middle); None, never a default, when nothing was issued."""
    if low is None or high is None:
        return None
    return term((low + high) / 2)


_INTENSITY = (
    r"(?:tr[eè]s|fort|hautement|extr[eê]mement|assez|plut[oô]t|peu|quasi(?:ment)?|presque|"
    r"moins|plus|tout\s+[àa]\s+fait|highly|very|quite|rather|most|more|less|almost|nearly|"
    r"virtually|extremely)"
)
_TERMS = (
    r"(?:"
    r"[àa]\s+peu\s+pr[eè]s\s+aussi\s+probables?\s+qu['’]improbables?"
    r"|(?:un(?:e)?\s+chance\s+sur\s+deux|even\s+chance|roughly\s+even(?:\s+odds)?)"
    rf"|(?:{_INTENSITY}[\s-]+)*(?:"
    r"(?:im)?probables?|(?:im)?probablement|vraisemblables?|invraisemblables?|"
    r"vraisemblablement|in[ée]vitables?|in[ée]vitablement|incertaine?s?|"
    r"(?:un)?likely|(?:im)?probable|(?:im)?probably|unavoidable|inevitabl[ey]"
    r")"
    rf"|(?:{_INTENSITY}[\s-]+)+(?:certaine?s?|certain(?:ly)?|s[uû]re?s?|impossibles?|possibles?)"
    r"|sans\s+(?:aucun\s+)?doute|sans\s+nul\s+doute|[àa]\s+coup\s+s[uû]r|without\s+(?:a\s+)?doubt"
    r"|(?:est|serait|sera|reste|para[iî]t|semble|is|seems)\s+(?:certaine?|impossible|certain)\b"
    r")"
)
_TERM = re.compile(rf"(?<!\w){_TERMS}(?!\w)", re.I)
_ARABIC = re.compile(
    r"(?:من\s+)?(?:غير\s+)?(?:المحتمل|المرجح|المستبعد|المؤكد)(?:\s+جد[اًا]+)?|"
    r"(?:محتمل|مرجح|مستبعد|مستحيل|مؤكد)(?:\s+جد[اًا]+)?"
)
# "15 %", "15–20 %", "0,35 de probabilité": figures are the engine's business too.
_FIGURE = re.compile(
    r"(?:(?:une?|the|a)\s+)?(?:probabilit[ée]s?|chances?|risques?|likelihood|probability|odds)"
    r"\s+(?:de|d['’]|of|:|est\s+de|is)?\s*(?:environ\s+|about\s+|around\s+)?"
    r"\d{1,3}(?:[.,]\d+)?(?:\s?%)?(?:\s?(?:[–—-]|à|to|et)\s?\d{1,3}(?:[.,]\d+)?)?\s?%?"
    r"|\d{1,3}(?:[.,]\d+)?\s?%\s+(?:de\s+)?(?:probabilit[ée]|chances?|risques?|likelihood|probability)",
    re.I,
)
_VERB = re.compile(r"^(est|serait|sera|reste|para[iî]t|semble|is|seems)\s+", re.I)
_ADVERB = re.compile(r"(?:ment|ably|ibly|likely|doute|s[uû]r|doubt)$", re.I)


def find_terms(text: str) -> list[str]:
    """Probabilistic terms present in a text (quotes of sources included)."""
    return [m.group() for m in (*_TERM.finditer(text), *_ARABIC.finditer(text))]


def enforce_terms(text: str, probability: float | None) -> str:
    """Replace every probabilistic term and figure by the one fixed by code."""
    if not text:
        return text
    fixed = NO_PROBABILITY if probability is None else term(probability)

    def replace(match: re.Match[str]) -> str:
        found = match.group()
        verb = _VERB.match(found)
        if verb:
            return f"{verb.group(1)} {fixed}"
        if _ADVERB.search(found):
            return f"({fixed})"
        return fixed

    figure = (
        "une probabilité non établie"
        if probability is None
        else f"une probabilité de {probability:.0%}".replace("%", " %")
    )
    # Figures first: "probabilité" itself is not a term, but its number must be ours.
    text = _FIGURE.sub(lambda m: "\0", text)
    text = _TERM.sub(replace, text)
    text = _ARABIC.sub(lambda m: fixed, text)
    return text.replace("\0", figure)

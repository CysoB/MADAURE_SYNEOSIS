"""Lexical reading of claims already stored.

Tones, stances and factions are inferences. They are not written back as facts.
A stance is emitted only when the claim text itself contains an explicit cue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STANCES = ("ally", "partner", "neutral", "rival", "hostile", "conflict")

_CUES: tuple[tuple[str, str, float], ...] = (
    (r"\b(guerre|war|frappes|airstrike|combat|invasion|bombard)\w*", "conflict", 0.7),
    (
        r"\b(hostile|ennemi|enemy|condamne|condemns|sanction|rupture|menace|threat)\w*",
        "hostile",
        0.6,
    ),
    (r"\b(alli[ée]s?|allies|alliance|soutien militaire)\b", "ally", 0.65),
    (r"\b(partenariat|partnership|coop[ée]ration|accord|treaty|agreement)\b", "partner", 0.55),
    (r"\b(rival|concurrent|competition)\w*", "rival", 0.5),
    (r"\b(pourparlers|m[ée]diation|talks|ceasefire|cessez-le-feu)\b", "neutral", 0.45),
)

_NEG = re.compile(
    r"\b(attaque|attack|tu[ée]|killed|mort|dead|crise|crisis|sanction|guerre|war|"
    r"condamne|condemns|rupture|menace|threat|violence|protest)\w*",
    re.I,
)
_POS = re.compile(
    r"\b(accord|agreement|coop[ée]ration|paix|peace|soutien|support|accord[ée]|"
    r"partenariat|partenership|cessez-le-feu|ceasefire)\w*",
    re.I,
)


@dataclass(frozen=True)
class Tone:
    label: str
    score: float


@dataclass(frozen=True)
class StanceHit:
    stance: str
    confidence: float


def tone_of(text: str) -> Tone:
    neg = len(_NEG.findall(text))
    pos = len(_POS.findall(text))
    if neg == 0 and pos == 0:
        return Tone("neutral", 0.0)
    score = (pos - neg) / (pos + neg)
    if neg and pos:
        return Tone("mixed", score)
    return Tone("negative" if score < 0 else "positive", score)


def stance_of(text: str) -> StanceHit | None:
    for pattern, stance, confidence in _CUES:
        if re.search(pattern, text, re.I):
            return StanceHit(stance, confidence)
    return None

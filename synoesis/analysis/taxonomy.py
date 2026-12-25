"""Category list of SYNOESIS and its correspondence with PLOVER and ACLED.

A category says what an event is about (a PLOVER *context*); a PLOVER type says what an actor
did to another one. The default type of a category can be replaced by an explicit action found
in the text. An event outside political interaction (weather, sport, culture...) has no
PLOVER type: it stays empty rather than being forced into one.
"""

from __future__ import annotations

import re
from typing import Literal

VERSION = "taxonomy-v4"
Category = Literal[
    "political_violence",
    "protest",
    "diplomacy",
    "domestic_politics",
    "defense",
    "justice",
    "economy",
    "energy",
    "technology",
    "natural_disaster",
    "accident",
    "cyber",
    "sport",
    "health",
    "society",
    "culture",
    "other",
]
CATEGORIES: tuple[str, ...] = Category.__args__  # type: ignore[attr-defined]

# Added in v4 -> what v3 would have answered (keeps benches comparable between versions).
V3_PARENT = {"justice": "other", "accident": "other", "culture": "other"}

# As the screens name them.
LABELS = {
    "political_violence": "Conflits et sécurité",
    "protest": "Manifestation",
    "diplomacy": "Diplomatie",
    "domestic_politics": "Politique intérieure",
    "defense": "Défense",
    "justice": "Justice et criminalité",
    "economy": "Économie et finance",
    "energy": "Énergie",
    "technology": "Technologie",
    "cyber": "Cybersécurité",
    "sport": "Sport",
    "natural_disaster": "Catastrophe naturelle",
    "health": "Santé",
    "society": "Société et environnement",
    "accident": "Accident",
    "culture": "Culture et médias",
    "other": "Autre",
}

DEFINITIONS = {
    "political_violence": "armed clash, attack, bombing or terrorism",
    "protest": "demonstration, strike, riot",
    "diplomacy": "relations, talks, sanctions or agreements between states",
    "domestic_politics": "elections, government, parliament, parties, public administration",
    "defense": "armed forces, weapons and military posture, without a described attack",
    "justice": "crime, police, courts, prison, investigations",
    "economy": "markets, companies, prices, trade, jobs, public finance",
    "energy": "oil, gas, electricity, nuclear power, mining",
    "technology": "digital industry, AI, space, science",
    "natural_disaster": "earthquake, flood, storm, fire, drought, eruption",
    "accident": "industrial, road, air or sea accident without intent",
    "cyber": "hacking, data breach, network outage",
    "sport": "competition, athletes, clubs",
    "health": "disease, hospitals, medicine",
    "society": "education, migration, religion, environment, living conditions",
    "culture": "arts, media, entertainment, history, portraits",
    "other": "only when nothing above applies",
}

# The 18 PLOVER event types of the project's README: the 16 of the current manual, plus
# INVESTIGATE and CRIME, which the manual folds into other types.
PLOVER_TYPES = (
    "AGREE", "CONSULT", "SUPPORT", "CONCEDE", "COOPERATE", "AID", "RETREAT", "REQUEST",
    "ACCUSE", "REJECT", "THREATEN", "PROTEST", "SANCTION", "MOBILIZE", "COERCE", "ASSAULT",
    "INVESTIGATE", "CRIME",
)  # fmt: skip
_DEFAULT_PLOVER = {
    "political_violence": "ASSAULT",
    "protest": "PROTEST",
    "diplomacy": "CONSULT",
    "defense": "MOBILIZE",
    "justice": "CRIME",
    "cyber": "COERCE",
}
# Explicit actions, checked in order; only for categories where actors interact.
_ACTIONS: list[tuple[str, str]] = [
    ("SANCTION", r"\bsanction\w*|\bembargo\b|expuls\w+|expel\w*|عقوبات"),
    ("RETREAT", r"cessez-le-feu|cease-?fire|retrait des troupes|withdraw\w*|وقف إطلاق النار"),
    ("AGREE", r"\baccord\b|\bagreement\b|\btreaty\b|\btraité\b|اتفاق"),
    ("AID", r"aide humanitaire|humanitarian aid|مساعدات"),
    ("THREATEN", r"\bmenac\w+|\bthreat\w*|\bultimatum\b|تهدد|يهدد"),
    ("ACCUSE", r"\baccus\w+|\bdénonc\w+|\bcondemn\w*|\bcondamne\w* (l|les|la)\b|يتهم|تتهم"),
    ("REJECT", r"\brejett\w+|\bréfut\w+|\breject\w*|\brefus\w+|يرفض|ترفض"),
    ("CONCEDE", r"\blibér\w+ (des|les) (otages|prisonniers)|releas\w+ (hostages|prisoners)"),
    ("REQUEST", r"\bdemand\w+ à\b|\bappelle\w* à\b|\bcalls? (on|for)\b|\burges?\b|يدعو|تدعو"),
    ("SUPPORT", r"\bsoutien\b|\bsouti\w+|\bsupports?\b|\bbacks\b|تدعم"),
    ("COOPERATE", r"\bcoopérat\w+|\bcooperat\w+|تعاون"),
]
_INTERACTION = frozenset({"diplomacy", "domestic_politics", "defense", "energy", "economy"})

_ACLED = {
    "protest": "Protests",
    "political_violence": "Battles",
    "defense": "Strategic developments",
}
_ACLED_CUES = [
    (
        "Explosions/Remote violence",
        r"bomb\w*|explosi\w*|\bdrone|missile|frappe|airstrike|shelling|قصف|انفجار",
    ),
    ("Violence against civilians", r"civil\w*|kidnap\w*|enlèv\w*|massacre|villageois|مدني"),
    ("Riots", r"émeut\w*|\briot\w*|شغب"),
]


_INVESTIGATE = re.compile(
    r"enquêt\w*|investigat\w*|perquisition\w*|\bprocès\b|\btrial\b|\bprobe\b|تحقيق|محاكمة", re.I
)


def plover_type(category: str, text: str) -> str | None:
    if category == "justice" and _INVESTIGATE.search(text):
        return "INVESTIGATE"
    if category in _INTERACTION:
        for name, pattern in _ACTIONS:
            if re.search(pattern, text, re.I):
                return name
    return _DEFAULT_PLOVER.get(category)


def acled_type(category: str, text: str) -> str | None:
    if category in ("political_violence", "protest"):
        for name, pattern in _ACLED_CUES:
            if (name == "Riots") == (category == "protest") and re.search(pattern, text, re.I):
                return name
    return _ACLED.get(category)

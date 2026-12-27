"""Short-term QA memory for one conversation.

The memory keeps the subject, countries and period. It is not a source of facts.
A follow-up question borrows that frame. A new subject drops it. An anaphoric
question with no open conversation asks for a clarification instead of guessing.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from synoesis.core.geo import detect_countries

Relation = Literal["new", "follow", "clarify"]
_NEW = re.compile(
    r"\b(nouveau sujet|autre sujet|oublie|nouvelle question|changeons de sujet|à la place|"
    r"au lieu)\b",
    re.I,
)
_FOLLOW = re.compile(
    r"^(et |aussi |maintenant |compare|ajoute|approfondis|quels |quelles |quelle |qui |cela|"
    r"ça |cette |ce |les principaux|précise)\b",
    re.I,
)
_ADD = re.compile(r"\b(compare|ajoute|également|aussi|avec le|avec la|avec les)\b", re.I)
_ANAPHORA = re.compile(
    r"\b(ça|cela|celui-ci|celui-là|cette situation|le deuxième|les principaux acteurs|"
    r"approfondis)\b",
    re.I,
)
_DAY_WORDS = {"sept": 7, "quinze": 15, "trente": 30, "soixante": 60}
_DAYS = re.compile(
    r"\b(\d{1,3}|sept|quinze|trente|soixante)\s+(?:derniers?\s+)?jours\b",
    re.I,
)
_WEEK = re.compile(r"\b(cette semaine|semaine dernière|7 derniers jours)\b", re.I)
_MONTH = re.compile(r"\b(ce mois|mois dernier|30 derniers jours)\b", re.I)


@dataclass
class Turn:
    question: str
    countries: list[str]
    at: datetime
    excerpt: str = ""


@dataclass
class Memory:
    session_id: str
    user_id: str
    subject: str = ""
    countries: list[str] = field(default_factory=list)
    date_from: datetime | None = None
    date_to: datetime | None = None
    entities: list[str] = field(default_factory=list)
    turns: list[Turn] = field(default_factory=list)
    summary: str = ""
    stamp: str = ""
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def expired(self, now: datetime, ttl: timedelta) -> bool:
        return now - self.updated_at > ttl


@dataclass
class Resolution:
    relation: Relation
    question: str
    countries: list[str]
    date_from: datetime | None
    date_to: datetime | None
    focus: str | None
    stale: bool
    clarify: str | None = None


class SessionStore:
    def __init__(self, ttl: timedelta = timedelta(hours=6), max_turns: int = 8) -> None:
        self.ttl = ttl
        self.max_turns = max_turns
        self._rows: dict[tuple[str, str], Memory] = {}
        self._lock = threading.Lock()

    def get(self, user_id: str, session_id: str, now: datetime | None = None) -> Memory | None:
        now = now or datetime.now(UTC)
        with self._lock:
            row = self._rows.get((user_id, session_id))
            if row is None:
                return None
            if row.expired(now, self.ttl):
                del self._rows[(user_id, session_id)]
                return None
            return row

    def reset(self, user_id: str, session_id: str) -> None:
        with self._lock:
            self._rows.pop((user_id, session_id), None)

    def resolve(
        self,
        *,
        user_id: str,
        session_id: str | None,
        question: str,
        countries: list[str],
        date_from: datetime | None,
        date_to: datetime | None,
        stamp: str = "",
        now: datetime | None = None,
    ) -> Resolution:
        now = now or datetime.now(UTC)
        memory = self.get(user_id, session_id, now) if session_id else None
        relation = _relation(question, memory)
        if relation == "clarify":
            return Resolution(
                "clarify",
                question,
                countries,
                date_from,
                date_to,
                None,
                False,
                "La question renvoie à un échange précédent, et aucune conversation n'est ouverte.",
            )
        if relation == "new" or memory is None:
            mentioned = detect_countries(question)
            return Resolution(
                "new",
                question,
                _unique([*(c.upper() for c in countries), *mentioned]),
                date_from,
                date_to,
                None,
                False,
            )
        stale = bool(stamp and memory.stamp and stamp != memory.stamp)
        mentioned = detect_countries(question)
        merged = _unique([*memory.countries, *(c.upper() for c in countries), *mentioned])
        stated = _stated_period(question, now)
        return Resolution(
            "follow",
            question,
            merged,
            stated or date_from or memory.date_from,
            now if stated else (date_to or memory.date_to),
            (memory.summary or memory.subject)[:240],
            stale,
        )

    def record(
        self,
        *,
        user_id: str,
        session_id: str,
        question: str,
        countries: list[str],
        date_from: datetime | None,
        date_to: datetime | None,
        entities: list[str],
        excerpt: str,
        stamp: str = "",
        now: datetime | None = None,
    ) -> Memory:
        now = now or datetime.now(UTC)
        with self._lock:
            row = self._rows.get((user_id, session_id))
            if row is None or row.expired(now, self.ttl):
                row = Memory(session_id=session_id, user_id=user_id, subject=question.strip()[:240])
            row.countries = _unique([*row.countries, *(c.upper() for c in countries)])
            if date_from is not None:
                row.date_from = date_from
            if date_to is not None:
                row.date_to = date_to
            row.entities = _unique([*row.entities, *entities])[:12]
            row.turns.append(
                Turn(
                    question=question.strip(),
                    countries=list(row.countries),
                    at=now,
                    excerpt=excerpt[:280],
                )
            )
            row.stamp = stamp or row.stamp
            row.updated_at = now
            if len(row.turns) > self.max_turns:
                row.summary = " ; ".join(
                    f"{turn.question[:80]}" for turn in row.turns[-self.max_turns :]
                )[:240]
                row.subject = row.summary
                row.turns = row.turns[-4:]
            self._rows[(user_id, session_id)] = row
            return row


def _relation(question: str, memory: Memory | None) -> Relation:
    if _NEW.search(question):
        return "new"
    if memory is None or not memory.subject:
        return "clarify" if _ANAPHORA.search(question) else "new"
    mentioned = detect_countries(question)
    explicit_follow = question.strip().lower().startswith("et ") or bool(_ADD.search(question))
    if (
        mentioned
        and not set(mentioned) & set(memory.countries)
        and len(question.split()) >= 7
        and not explicit_follow
    ):
        return "new"
    if _FOLLOW.search(question.strip()) or _ADD.search(question):
        return "follow"
    if not mentioned:
        return "follow"
    return "follow"


def _stated_period(question: str, now: datetime) -> datetime | None:
    if match := _DAYS.search(question):
        raw = match.group(1).lower()
        days = int(raw) if raw.isdigit() else _DAY_WORDS[raw]
        return now - timedelta(days=days)
    if _MONTH.search(question):
        return now - timedelta(days=30)
    if _WEEK.search(question):
        return now - timedelta(days=7)
    return None


def _unique(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return seen

"""Deterministic router: rules and keywords, no LLM. It only reads the analyst's question,
never collected content, and picks among enumerated routes."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from synoesis.agents.schemas import Intent, Tier
from synoesis.core.geo import detect_countries
from synoesis.processing.injection import RegexDetector
from synoesis.retrieval.hybrid_search import SearchFilters

MAX_QUESTION_CHARS = 1000
GroupBy = Literal["source", "country", "language", "day"]

_INTENTS: list[tuple[Intent, re.Pattern[str]]] = [
    (
        Intent.FORECAST,
        re.compile(
            r"\b(prévoi\w*|prévision\w*|prédi\w*|forecast\w*|predict\w*|scénarios?|scenarios?|"
            r"probabilit\w*|va-t-(il|elle)|vont-ils|will\b.{0,40}\b(happen|escalate|continue)|"
            r"dans les? \d+ (prochains? )?(mois|semaines|ans)|in the next \d+|à venir|futur\w*|"
            r"next (month|year|weeks?))\b|予測|見通し",
            re.I,
        ),
    ),
    (
        Intent.CORRELATION,
        re.compile(
            r"\b(corrél\w*|correlat\w*|liens? entre|relations? entre|relationship between|"
            r"links? between|pourquoi|why|causes?|expliqu\w*|explain\w*|facteurs?|factors?|"
            r"impact (de|du|des|of))\b|なぜ|原因",
            re.I,
        ),
    ),
    (
        Intent.COUNT,
        re.compile(r"\b(combien|how many|nombre (de|d')|number of|count)\b|何件|いくつ", re.I),
    ),
    (
        Intent.LIST,
        re.compile(
            r"\b(liste[rz]?|list|énumère|enumerate|quelles sources|which sources|what sources)\b|一覧",
            re.I,
        ),
    ),
    (
        Intent.SUMMARY,
        re.compile(
            r"\b(résum\w*|summar\w*|que s'est-il passé|what happened|quoi de neuf|what's new|"
            r"fais le point|overview|synthèse|digest)\b|まとめ|要約",
            re.I,
        ),
    ),
]
_GROUP_BY: list[tuple[GroupBy, re.Pattern[str]]] = [
    ("source", re.compile(r"\b(par|by|per) (source|média|media|outlet)s?\b", re.I)),
    ("country", re.compile(r"\b(par|by|per) (pays|country|countries)\b", re.I)),
    ("language", re.compile(r"\b(par|by|per) (langue|language)s?\b", re.I)),
    ("day", re.compile(r"\b(par|by|per) (jour|day)s?\b", re.I)),
]
_PERIODS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"aujourd'hui|today|今日|24 ?h|24 heures|24 hours|dernières heures", re.I), 1),
    (re.compile(r"\bhier\b|yesterday|昨日", re.I), 2),
    (
        re.compile(
            r"cette semaine|this week|past week|last week|semaine dernière|今週|7 derniers jours|"
            r"ces derniers jours|ces jours-ci|récemment|recent(ly)?|last few days|past few days|"
            r"この数日|最近",
            re.I,
        ),
        7,
    ),
    (
        re.compile(
            r"ce mois|this month|past month|last month|mois dernier|今月|30 derniers jours", re.I
        ),
        30,
    ),
]
_COMPARE = re.compile(
    r"\b(compar\w*|versus|vs\.?|différence entre|difference between|par rapport à|"
    r"contrairement|evolution|évolution|tendance|trend)\b|比較",
    re.I,
)
_INVESTIGATE = re.compile(
    r"\b(enquête|investigu\w*|investigat\w*|analyse approfondie|in-depth|deep dive|"
    r"dossier complet)\b",
    re.I,
)
_LONG_HORIZON = re.compile(
    r"\b(\d{2,3}|[2-9]\d?) (prochains? )?(mois|months|ans|years)\b|\b(long terme|long-term)\b",
    re.I,
)
_LAST_N_DAYS = re.compile(r"(\d{1,3}) (derniers jours|last days|days|jours)", re.I)
_SOURCES_WORD = re.compile(r"\bsources?\b|médias|outlets|情報源", re.I)


class Route(BaseModel):
    tier: Tier
    intent: Intent | None
    reason: str
    filters: SearchFilters
    group_by: GroupBy | None = None
    list_target: Literal["sources", "documents"] | None = None


def _period(question: str, now: datetime) -> datetime | None:
    if match := _LAST_N_DAYS.search(question):
        return now - timedelta(days=int(match.group(1)))
    for pattern, days in _PERIODS:
        if pattern.search(question):
            return now - timedelta(days=days)
    return None


def t2_reason(question: str, intent: Intent, filters: SearchFilters) -> str | None:
    """Explainable rules sending a question to a T2 investigation (None: stays T0/T1)."""
    if intent in (Intent.FORECAST, Intent.CORRELATION):
        return f"{intent.value} -> T2 investigation"
    if _INVESTIGATE.search(question):
        return "explicit investigation request -> T2"
    if _COMPARE.search(question) and intent not in (Intent.COUNT, Intent.LIST):
        return "comparison -> T2"
    if len(filters.countries) >= 3:
        return f"{len(filters.countries)} zones -> T2"
    if _LONG_HORIZON.search(question):
        return "long time horizon -> T2"
    return None


def route(question: str, include_probation: bool = False, now: datetime | None = None) -> Route:
    now = now or datetime.now(UTC)
    filters = SearchFilters(
        date_from=_period(question, now),
        countries=detect_countries(question),
        include_probation=include_probation,
    )
    if len(question) > MAX_QUESTION_CHARS:
        return Route(tier=Tier.REJECTED, intent=None, reason="question too long", filters=filters)
    if RegexDetector().scan(question).suspected:
        return Route(
            tier=Tier.REJECTED,
            intent=None,
            reason="instruction-like content in question",
            filters=filters,
        )
    intent = next((i for i, pattern in _INTENTS if pattern.search(question)), Intent.FACTUAL)
    if reason := t2_reason(question, intent, filters):
        return Route(tier=Tier.T2, intent=intent, reason=reason, filters=filters)
    if intent == Intent.COUNT:
        group_by = next((g for g, p in _GROUP_BY if p.search(question)), None)
        return Route(
            tier=Tier.T0,
            intent=intent,
            reason="count -> parameterized SQL",
            filters=filters,
            group_by=group_by,
        )
    if intent == Intent.LIST:
        target: Literal["sources", "documents"] = (
            "sources" if _SOURCES_WORD.search(question) else "documents"
        )
        return Route(
            tier=Tier.T0,
            intent=intent,
            reason=f"list {target} -> parameterized SQL",
            filters=filters,
            list_target=target,
        )
    return Route(
        tier=Tier.T1, intent=intent, reason=f"{intent.value} -> Research agent", filters=filters
    )

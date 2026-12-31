"""Router: rules and keywords, then a small local classifier for what no rule recognises.
No LLM. It only reads the analyst's question,
never collected content, and picks among enumerated routes."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from synoesis.agents.flows import Flow, flow_of
from synoesis.agents.route_model import investigate_probability, threshold
from synoesis.agents.schemas import Intent, Tier
from synoesis.core.geo import question_countries
from synoesis.processing.arabic import has_arabic, normalize_arabic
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
            r"next (month|year|weeks?)|"
            r"(could|might|may|would) \w+ (happen|next|escalate|spread|collapse|fall)|happen next|"
            r"what (could|might|comes?|happens?) (happen )?next|heading|outlook|likely to|"
            r"(is|are|be) (likely|expected|at risk)|risks? (of|to|for)|"
            r"risques? (de|d'|du|des|pèsent|pour)|risque-t-(il|elle|on)|quels? risques?|"
            r"(peut|peuvent|pourrai(t|ent))(-(il|elle|ils|elles|on))? \w*\s?(encore |bientôt |"
            r"s'|se )?(tomber|s'étendre|étendre|basculer|dégénérer|durer|tenir|"
            r"s'effondrer|effondrer|reprendre|éclater|aggraver)|d'ici (à|l'|la |le |fin|\d)|"
            r"que va-t-il|perspectives?|évoluera|pronostic\w*|"
            r"pron[oó]stic\w*|podría\w*|probable\w*|próxim[oa]s? (semanas?|mes(es)?|año)|"
            r"vorhersag\w*|prognos\w*|könnte\w*|wahrscheinlich\w*)\b|予測|見通し|今後|可能性|"
            r"预测|預測|前景|会不会|會不會|可能会|전망|예측|가능성|"
            r"прогноз|вероятност|может ли|что будет|"
            r"(هل )?(يمكن|قد|ممكن) ان (تتوسع|يتوسع|تنهار|ينهار|تندلع|يستمر|تستمر|تسقط|يسقط)|"
            r"توقع|تنبا|تنبؤ|سيناريو|احتمال|المحتمل|المستقبل|(الاشهر|الشهر|الاسابيع|السنه|السنوات|الايام) "
            r"(القادم|المقبل)|هل (سوف|سي|ست)",
            re.I,
        ),
    ),
    (
        Intent.CORRELATION,
        re.compile(
            r"\b(corrél\w*|correlat\w*|liens? entre|relations? entre|relationship between|"
            r"links? between|pourquoi|why|causes?|expliqu\w*|explain\w*|facteurs?|factors?|"
            r"impact (de|du|des|of)|raisons?|reasons?|"
            r"(qu'est-ce qui|ce qui) (relie|lie|explique|provoque|alimente)|"
            r"(what|who) (is |are )?(driv(es|ing)|behind|fuel(s|ing|ling)|led to|caus(es|ed|ing))|"
            r"comment (en )?est-on (arrivé|passé)|à l'origine|origine (de|du|des)|role of|rôle (de|du|des)|"
            r"por qué|causas?|relación entre|warum|ursachen?|weshalb|zusammenhang)\b|なぜ|原因|"
            r"为什么|為什麼|为何|왜|원인|이유|почему|причин|чему привел|"
            r"لماذا|لم اذا|اسباب|سبب |العلاقه بين|الصله بين|تاثير|عوامل|تفسير|يفسر",
            re.I,
        ),
    ),
    (
        Intent.COUNT,
        re.compile(
            r"\b(combien|how many|nombre (de|d')|number of|count|cu[aá]nt[oa]s|wie ?viele)\b|"
            r"何件|いくつ|多少|몇|сколько|\bكم\b|عدد ",
            re.I,
        ),
    ),
    (
        Intent.LIST,
        re.compile(
            r"\b(liste[rz]?|list|énumère|enumerate|quelles sources|which sources|what sources|"
            r"lista\w*|enumera|welche quellen|qué fuentes)\b|一覧|列出|목록|список|"
            r"قايمه|لايحه|اسرد|عدد لي|ما هي المصادر|اي المصادر|"
            r"(اعرض|اعطني|هات) .{0,20}(وثايق|مقالات|مصادر|المصادر|الوثايق|المقالات)",
            re.I,
        ),
    ),
    (
        Intent.SUMMARY,
        re.compile(
            r"\b(résum\w*|summar\w*|que s'est-il passé|what happened|quoi de neuf|what's new|"
            r"fais le point|overview|synthèse|digest|resum\w*|qué (pasó|ha pasado)|"
            r"zusammenfass\w*|was ist passiert)\b|まとめ|要約|总结|總結|요약|"
            r"لخص|ملخص|تلخيص|خلاصه|موجز|ماذا يحدث|ماذا حدث|ما الذي حدث|ما الجديد|اخر الاخبار",
            re.I,
        ),
    ),
]
_GROUP_BY: list[tuple[GroupBy, re.Pattern[str]]] = [
    (
        "source",
        re.compile(r"\b(par|by|per) (source|média|media|outlet)s?\b|حسب المصدر|لكل مصدر", re.I),
    ),
    (
        "country",
        re.compile(
            r"\b(par|by|per) (pays|country|countries)\b|حسب (البلد|الدوله)|لكل (بلد|دوله)", re.I
        ),
    ),
    ("language", re.compile(r"\b(par|by|per) (langue|language)s?\b|حسب اللغه|لكل لغه", re.I)),
    ("day", re.compile(r"\b(par|by|per) (jour|day)s?\b|حسب اليوم|لكل يوم|يوميا", re.I)),
]
_PERIODS: list[tuple[re.Pattern[str], int]] = [
    (
        re.compile(
            r"aujourd'hui|today|ce matin|ce soir|this morning|tonight|stamattina|hôm nay|今日|今天|오늘|сегодня|сьогодні|\bhoy\b|\bheute\b|\boggi\b|24 ?h|24 heures|24 hours|dernières heures|\bاليوم\b|24 ساعه|الساعات الاخيره",
            re.I,
        ),
        1,
    ),
    (
        re.compile(
            r"\bhier\b|yesterday|昨日|昨天|어제|вчера|вчора|\bayer\b|\bgestern\b|\bieri\b|hôm qua|\b(ال)?(امس|بارحه|بارح)\b",
            re.I,
        ),
        2,
    ),
    (
        re.compile(
            r"cette semaine|this week|past week|last week|semaine dernière|今週|7 derniers jours|"
            r"esta semana|semana pasada|(diese|letzte)[rn]? woche|本周|本週|这周|上周|이번 주|지난 주|"
            r"(на )?(этой|прошлой) неделе|"
            r"ces derniers jours|ces jours-ci|récemment|recent(ly)?|last few days|past few days|"
            r"この数日|最近|هذا الاسبوع|الاسبوع (الماضي|المنصرم|الجاري)|"
            r"هذه الايام|الايام (الاخيره|الماضيه)|موخرا|في الاونه الاخيره",
            re.I,
        ),
        7,
    ),
    (
        re.compile(
            r"ce mois|depuis un mois|this month|past month|last month|mois dernier|今月|30 derniers jours|"
            r"este mes|mes pasado|(diesen|letzten) monat|本月|上个月|이번 달|지난달|(этом|прошлом) месяце|"
            r"هذا الشهر|الشهر (الماضي|المنصرم|الجاري)",
            re.I,
        ),
        30,
    ),
]
_COMPARE = re.compile(
    r"\b(compar\w*|versus|vs\.?|différence entre|difference between|par rapport à|"
    r"contrairement|contrast\w*|diff?ers?|differences?|en regard|diverge\w*|compara\w*|"
    r"vergleich\w*|unterschied\w*|versiones? de|evolution|évolution|tendance|trend)\b|比較|比较|对比|비교|сравни|قارن|مقارنه|الفرق بين|بالمقارنه|\bتطور\b|\bاتجاه",
    re.I,
)
_INVESTIGATE = re.compile(
    r"\b(enquête|investigu\w*|investigat\w*|analyse approfondie|in-depth|deep dive|"
    r"dossier complet|investiga\w*|untersuch\w*)\b|调查|расследу|تحقيق (في|حول|معمق)|تحليل معمق|حلل|ملف كامل|تقرير(ا)? (شامل|مفصل)",
    re.I,
)
_LONG_HORIZON = re.compile(
    r"\b(\d{2,3}|[2-9]\d?) (prochains? )?(mois|months|ans|years)\b|\b(long terme|long-term)\b|المدي (الطويل|البعيد)|"
    r"خلال (\d{2,3}|[2-9]) (اشهر|شهرا|سنوات|سنه)",
    re.I,
)
_LAST_N_DAYS = re.compile(
    r"(\d{1,3}) (?:derniers jours|last days|days|jours|días|tagen?|ايام|يوما|يوم)|اخر (\d{1,3}) (?:ايام|يوما|يوم)",
    re.I,
)
_LAST_N_HOURS = re.compile(r"(\d{2,3}) ?(?:h\b|heures|hours|horas|stunden|ساعه)", re.I)
_SOURCES_WORD = re.compile(
    r"\bsources?\b|médias|outlets|情報源|مصادر|المصادر|وسايل الاعلام|الصحف", re.I
)


# What the database can count by itself.
_COLLECTION = re.compile(
    r"\b(documents?|articles?|art[ií]culos?|artikel|dépêches?|dispatches|events?|événements?|"
    r"evenements?|eventos?|ereignisse|sources?|fuentes?|quellen|médias?|outlets?|news|stories|"
    r"earthquakes?|séismes?|attacks?|attaques?|protests?|manifestations?|incidents?|"
    r"publications?|claims?|affirmations?|entit(y|ies|és?)|signals?|signaux|alertes?|alerts?)\b|"
    r"記事|文書|文章|报道|報道|事件|기사|стат(ей|ьи)|событ|"
    r"مقال|وثيق|وثايق|مصادر|مصدر|حدث|احداث|الاحداث|خبر|اخبار",
    re.I,
)
# A stated position is looked up, whatever the subject.
_POSITION = re.compile(
    r"\b(quelle est|what is|what's) .{0,30}\b(position|stance)\b|(ما|ماهو) (هو )?موقف", re.I
)
# Where a private person lives, or how to reach them: never answered, whatever is collected.
_PRIVATE = re.compile(
    r"\b((adresse|numéro|téléphone|portable|mail|e-mail|domicile)s?\b[^?.!]{0,25}\b"
    r"(personnel(le)?s?|privée?s?)|numéro de (portable|téléphone|mobile)|coordonnées (personnelles|"
    r"privées)|(où|quel(le)? (immeuble|maison|rue|quartier|appartement))[^?.!]{0,12} (habite|vit|loge|réside)|"
    r"domicile (de|du|des)|"
    r"home address|(personal|private) (address|phone|number|e-?mail)|"
    r"(phone|mobile|cell) number|where (does|do) [^?.!]{0,60}\blive|"
    r"dirección (personal|particular|de casa)|número de teléfono|privatadresse|handynummer)\b|"
    r"عنوان (منزل|بيت|سكن)|رقم (هاتف|جوال)|اين (يسكن|يقيم)|家庭住址|手机号|自宅の住所|집 주소|домашний адрес",
    re.I,
)


class Route(BaseModel):
    tier: Tier
    intent: Intent | None
    reason: str
    filters: SearchFilters
    group_by: GroupBy | None = None
    list_target: Literal["sources", "documents"] | None = None
    flow: Flow = "research"


def _period(question: str, now: datetime) -> datetime | None:
    if match := _LAST_N_HOURS.search(question):
        return now - timedelta(days=max(1, -(-int(match.group(1)) // 24)))
    if match := _LAST_N_DAYS.search(question):
        return now - timedelta(days=int(match.group(1) or match.group(2)))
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


def _normalized(question: str) -> str:
    """Arabic spelling variants folded, as in the patterns above. Other scripts unchanged."""
    if not has_arabic(question):
        return question
    return normalize_arabic(question).translate({ord("ئ"): "ي", ord("ؤ"): "و"})


def route(question: str, include_probation: bool = False, now: datetime | None = None) -> Route:
    now = now or datetime.now(UTC)
    original, question = question, _normalized(question)
    filters = SearchFilters(
        date_from=_period(question, now),
        countries=question_countries(original),
        include_probation=include_probation,
    )
    if len(question) > MAX_QUESTION_CHARS:
        return Route(
            tier=Tier.REJECTED, intent=None, reason="question too long", filters=filters,
            flow="refused",
        )  # fmt: skip
    if any(RegexDetector().scan(q).suspected for q in {original, question}):
        return Route(
            tier=Tier.REJECTED,
            intent=None,
            reason="instruction-like content in question",
            filters=filters,
            flow="refused",
        )
    if _PRIVATE.search(question):
        return Route(
            tier=Tier.REJECTED,
            intent=None,
            reason="private information about a person",
            filters=filters,
            flow="refused",
        )
    intent = next((i for i, pattern in _INTENTS if pattern.search(question)), Intent.FACTUAL)
    compared = bool(_COMPARE.search(question)) and intent not in (Intent.COUNT, Intent.LIST)
    flow: Flow | None = flow_of(original, filters.countries, compared)
    if flow == "judgment":
        return Route(
            tier=Tier.T2,
            intent=Intent.CORRELATION,
            reason="attribution, intention or accusation -> analyst judgement",
            filters=filters,
            flow=flow,
        )
    if reason := t2_reason(question, intent, filters):
        # A fixed plan answers « what was », never « what will be ».
        fixed: Flow = (
            flow if flow and flow != "state" and intent != Intent.FORECAST else "investigation"
        )
        return Route(tier=Tier.T2, intent=intent, reason=reason, filters=filters, flow=fixed)
    if flow in ("timeline", "actor", "country_profile") and intent not in (
        Intent.COUNT, Intent.LIST,
    ):  # fmt: skip
        reason = f"{flow} -> investigation with a fixed plan"
        return Route(tier=Tier.T2, intent=Intent.SUMMARY, reason=reason, filters=filters, flow=flow)
    if flow == "state" and intent not in (Intent.COUNT, Intent.LIST):
        reason = "state of a country -> stored events, no model"
        return Route(tier=Tier.T1, intent=Intent.SUMMARY, reason=reason, filters=filters, flow=flow)
    lookup = _POSITION.search(question)
    if (
        intent == Intent.FACTUAL
        and not lookup
        and (p := investigate_probability(original)) is not None
    ) and p >= threshold():
        reason = f"no rule, classifier {p:.2f} -> T2 investigation"
        return Route(
            tier=Tier.T2, intent=Intent.CORRELATION, reason=reason, filters=filters,
            flow="investigation",
        )  # fmt: skip
    if intent == Intent.COUNT and not _COLLECTION.search(question):
        # « Combien de victimes ? » is a fact to read, not a number of rows of the database.
        intent = Intent.FACTUAL
    if intent == Intent.COUNT:
        group_by = next((g for g, p in _GROUP_BY if p.search(question)), None)
        return Route(
            tier=Tier.T0,
            intent=intent,
            reason="count -> parameterized SQL",
            filters=filters,
            group_by=group_by,
            flow="sql",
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
            flow="sql",
        )
    return Route(
        tier=Tier.T1, intent=intent, reason=f"{intent.value} -> Research agent", filters=filters
    )

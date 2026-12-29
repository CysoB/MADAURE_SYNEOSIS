"""How a question is answered, beyond its tier. Rules only, read on the question alone.

- state: « quoi de neuf au Niger ? », answered from the stored events without any model;
- judgment: attribution, intentions, future of a person, accusation: rival hypotheses and
  evidence, never a verdict;
- country_profile, timeline, actor, compare: recurring investigations with a plan written by
  code; an open question keeps the plan of the supervisor (investigation)."""

from __future__ import annotations

import re
from typing import Literal

from synoesis.core.geo import CITIES, without_countries
from synoesis.processing.arabic import normalize_arabic

Flow = Literal[
    "sql", "state", "research", "investigation", "country_profile", "timeline", "actor",
    "compare", "judgment", "refused",
]  # fmt: skip
FIXED: tuple[Flow, ...] = ("country_profile", "timeline", "actor", "compare", "judgment")
FLOW_FR: dict[str, str] = {
    "sql": "Chiffre ou liste", "state": "État sans modèle", "research": "Réponse rapide",
    "investigation": "Enquête libre", "country_profile": "Profil pays",
    "timeline": "Chronologie", "actor": "Fiche acteur", "compare": "Comparaison de deux pays",
    "judgment": "Jugement d'analyste", "refused": "Refusée",
}  # fmt: skip

_JUDGMENT = re.compile(
    # attribution
    r"\bqui (est|sont|se cache|se trouve|se tient)\s?(vraiment |réellement )?(derrière|responsables? d|"
    r"à l'origine d|coupables? d)|\bà qui (attribuer|imputer|profite)|"
    r"\bqui a (vraiment |réellement )?(commandité|ordonné|orchestré|planifié|saboté|empoisonné|tué|assassiné)|"
    r"\bwho (is|was|are|were) (really |actually )?(behind|responsible for|to blame|the mastermind)|"
    r"\bwho (really )?(ordered|orchestrated|masterminded|sabotaged|poisoned|killed|murdered)\b|"
    r"\bquién(es)? (está|están) detrás|\bwer steckt hinter|\bchi c'è dietro|"
    # imputed intentions
    r"\bque (veut|veulent|cherche|cherchent|manigance|trame)\b[^?]{0,40}\b(vraiment|réellement|au fond)|"
    r"\b(véritables?|vraies|réelles) (intentions?|motivations?|objectifs?)|\bintentions? (réelles?|cachées?|secrètes?)|"
    r"\bquelles sont les intentions|\bwhat (are|is) \w+(['’]s)? (\w+ )?(real |true |hidden )?(intentions?|motives?)|"
    r"\bwhat does [^?]{2,40} really want|\b(real|true|hidden) (intentions?|motives?)|"
    r"\bverdaderas intenciones|\bwahren absichten|"
    # accusation
    r"\b(est|sont|serait|était)[- ](il|elle|ils|elles)[^?]{0,20}\b(corrompue?s?|coupables?|complices?|"
    r"espion(ne)?s?|terroristes?|criminel(le)?s?|traîtres?|impliquée?s?)\b|"
    r"\b(is|was|are) [^?]{2,40}\b(corrupt|guilty|complicit|a spy|a terrorist|a criminal|a traitor)\b|"
    r"\ba-t-(il|elle) (détourné|trahi|corrompu|commandité|couvert)|"
    r"\bes (culpable|corrupto|corrupta|cómplice)|\bist \w+ (\w+ )?(korrupt|schuldig)|"
    # future of a person
    r"\bva-t-(il|elle) (démissionner|être (arrêtée?|renversée?|assassinée?|limogée?|destituée?|jugée?)|fuir|"
    r"trahir|mourir)|"
    r"\bwill [^?]{2,40}\b(resign|step down|be (arrested|ousted|killed|jailed|impeached)|flee|defect)\b|"
    # other scripts
    r"من يقف (وراء|خلف)|من المسوول عن|(النوايا|نوايا) |(فاسد|متورط|مذنب|خاين)|هل (سي|سوف ي)(ستقيل|عتقل|هرب)|"
    r"кто (стоит за|виноват|заказал)|намерения|виновен|хто стоїть за|"
    r"幕后(黑手|主使)|真实意图|是否(有罪|腐败)|黒幕|真の狙い|本当の狙い|배후|진짜 의도",
    re.I,
)  # fmt: skip
_PROFILE = re.compile(
    r"\b(profil|fiche)[- ](du )?pays\b|\b(profil|fiche|portrait) (complete?t? )?(du|de la|de l'|des|de) (?=pays|\w)|"
    r"\bcountry (profile|brief|sheet)\b|\bprofile of\b|\bperfil (del?|de la) |\bländerprofil\b|"
    r"ملف (دوله|بلد)|国家概况|国別プロフィール|профиль страны|국가 개요",
    re.I,
)
_ACTOR = re.compile(
    r"\b(fiche|dossier|portrait|profil)( d')?( de l')? ?acteur\b|\b(dresse|établis|fais)[- ](moi )?(le |la |une? )?"
    r"(fiche|portrait|dossier|profil) (de|du|sur)\b|\bactor (sheet|profile|card)\b",
    re.I,
)
_TIMELINE = re.compile(
    r"\bchronologie\b|\bchronolog(y|ical)\b|\btimeline\b|\bfrise\b|\bretrace[rz]?\b|"
    r"\bcronolog[ií]a\b|\bzeitleiste\b|\bchronologi(e|sch)\b|التسلسل الزمني|تسلسل زمني|хронологи|时间线|時間線|"
    r"年表|時系列|연표|타임라인",
    re.I,
)
_STATE = re.compile(
    r"quoi de neuf|du nouveau|que se passe(-t-il)?|qu'est-ce qui se passe|que s'est-il passé|"
    r"qu'y a-t-il de nouveau|(quelles sont )?les (dernières )?(nouvelles|actualités|infos|informations)|"
    r"dernières (nouvelles|actualités|infos)|quelle est la situation( actuelle)?|(la )?situation actuelle|"
    r"où en est( la situation)?|l'actualité|"
    r"what('s| is) (new|happening|going on)|what('s| is) the (latest|situation|news)|what (has )?happened|"
    r"(any|latest|recent) (news|updates?)|latest (from|in|on)|"
    r"qué (pasa|está pasando|ha pasado|pasó|hay de nuevo)|últimas noticias|novedades|"
    r"was (ist )?(los|passiert|gibt es neues)|neuigkeiten|cosa (succede|sta succedendo|è successo)|ultime notizie|"
    r"что (происходит|нового|случилось)|последние новости|що (відбувається|нового|сталося)|"
    r"ما الجديد|ماذا (يحدث|يجري|حدث|جري)|ما الذي (يحدث|حدث)|(اخر|احدث) (الاخبار|المستجدات)|ما (اخر|احدث) (الاخبار|المستجدات)|"
    r"何が(起き|起こ)(ていますか|ている|た|った|りましたか)?|最新(情報|ニュース)|"
    r"发生了什么|發生了什麼|最新(消息|情况|情況|动态)|有什么(新消息|新闻)|"
    r"무슨 일이( (있었|일어났|벌어지고 있))?|최근 소식|최신 소식|co się dzieje|co nowego|có gì mới|chuyện gì đang xảy ra",
    re.I,
)
# A text is asked for: the model writes it.
_WRITTEN = re.compile(
    r"résum|synthèse|synthétis|rédige|fais le point|note de|expliqu|summar|write|brief me|digest|overview|"
    r"resum|zusammenfass|riassum|кратк|резюм|لخص|ملخص|تلخيص|خلاصه|موجز|まとめ|要約|总结|總結|概述|요약|podsum|tóm tắt",
    re.I,
)
_EMPTY = {
    "actuellement", "moment", "maintenant", "ensemble", "actuelle", "derniers", "dernières", "dernière",
    "dernier", "jours", "jour", "heures", "semaine", "semaines", "mois", "aujourd", "cette", "hier", "matin",
    "soir", "récemment", "depuis", "dans", "pour", "avec", "country", "today", "yesterday", "this", "week",
    "month", "last", "past", "days", "hours", "right", "current", "currently", "recent", "recently", "about",
    "from", "there", "over", "morning", "tonight", "esta", "semana", "hoy", "ayer", "diese", "woche",
    "letzte", "letzten", "heute", "gestern", "aktuell", "tagen", "oggi", "ieri", "questa", "settimana",
    "сегодня", "вчера", "неделе", "неделю", "этой", "дней", "последние", "последних", "сьогодні", "вчора",
    "اليوم", "امس", "هذا", "هذه", "الاسبوع", "الايام", "الاخيره", "الان", "حاليا", "الشهر", "خلال",
    "please", "svp", "plait", "plaît", "bonjour", "hello", "parle", "tell", "donne", "give", "moi",
}  # fmt: skip
_CJK_EMPTY = re.compile(
    r"今日|昨日|今週|最近|現在|今天|昨天|本周|這周|这周|目前|近期|오늘|어제|이번 ?주|지금|최근|では|"
    r"[のでてにはがをか？?。、的在了吗嗎呢에서의은는이가を]"
)
_ELISION = re.compile(r"\b(?:qu|[cdjlmnst])['’]", re.I)


def about_a_topic(question: str) -> bool:
    """Does something remain once the question words, the period and the countries are out?
    « Quoi de neuf au Niger ? » is a state; « quoi de neuf sur l'uranium au Niger ? » is not."""
    rest = without_countries(_STATE.sub(" ", question))
    words = re.findall(r"\w+", _ELISION.sub(" ", _CJK_EMPTY.sub(" ", rest)))
    for word in words:
        if word.isdigit() or word.casefold() in _EMPTY:
            continue
        if word in CITIES:  # « Gao »: a place, however short
            return True
        wide = any("぀" <= c <= "鿿" or "가" <= c <= "힣" for c in word)
        if len(word) >= (1 if wide else 4):
            return True
    return False


def flow_of(question: str, countries: list[str], comparison: bool) -> Flow | None:
    """The special way, or None: the tier then says it all."""
    folded = normalize_arabic(question).translate({ord("ئ"): "ي", ord("ؤ"): "و"})
    if _JUDGMENT.search(question) or _JUDGMENT.search(folded):
        return "judgment"
    if comparison:
        return "compare" if len(countries) == 2 else None
    if _TIMELINE.search(folded):
        return "timeline"
    if _ACTOR.search(folded):
        whole = bool(countries) and not about_a_topic(_ACTOR.sub(" ", folded))
        return "country_profile" if whole else "actor"  # « un profil du Niger »
    if _PROFILE.search(folded):
        # « Profil du Niger » is about the country, « profil de Tiani » about a person.
        return (
            "country_profile"
            if countries and not about_a_topic(_PROFILE.sub(" ", folded))
            else "actor"
        )
    if _STATE.search(folded) and not _WRITTEN.search(folded) and not about_a_topic(folded):
        return "state"
    return None

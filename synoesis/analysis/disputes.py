"""Deterministic detector of disagreements between two statements about one event.

It compares what code can compare: tolls, opposite states, negation, days, places, who does
what. It reports a disagreement between two versions, with both values; it never says which
one is right. Finer oppositions are left to the NLI model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from synoesis.processing.arabic import normalize_arabic
from synoesis.processing.facts import numbers

DETECTOR = "rules-v1"
Kind = Literal["number", "date", "place", "role", "negation", "opposite"]
SAME_SUBJECT = 0.45  # vectors: under it two statements are about different things
SAME_ACTION = 0.72
TOLL_GROWS = timedelta(hours=6)


@dataclass(frozen=True)
class Statement:
    text: str
    language: str | None = None
    subject: str = ""
    object: str = ""
    at: datetime | None = None  # publication
    place: str | None = None  # a city, or None
    lonlat: tuple[float, float] | None = None


@dataclass(frozen=True)
class Dispute:
    kind: Kind
    left: str
    right: str
    reason: str
    detail: dict[str, str] = field(default_factory=dict)


def _fold(text: str) -> str:
    return normalize_arabic(text).casefold().replace("’", "'")


def _any(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


# --- tolls -----------------------------------------------------------------------------------

_TOLL = {
    "morts": _any(
        r"\bmort(?:e?s)?\b|\btué\w*|\bvictimes?\b|coûté la vie|\bkill\w*|\bdead\b|\bdeaths?\b|\bdied\b|\bfatalit\w+",
        r"قتل|مقتل|قتيل|شهيد|شهداء|استشهاد|وفاة|مصرع|死亡|死者|遇难|遇難|身亡|丧生|사망|숨[졌진]|погиб|загин|убит",
        r"\bmuert\w+|\btote\b|getötet|\bmorti\b|zginę\w+|thiệt mạng|tử vong",
    ),
    "blessés": _any(
        r"\bbless\w+|\binjur\w+|\bwounded\b|جريح|جرحي|اصاب|受伤|受傷|負傷|けが|重軽傷|부상|ранен|поранен",
        r"\bherid\w+|verletzt\w*|\bferit\w+|\brann\w+|bị thương",
    ),
    "disparus": _any(
        r"\bdisparu\w*|\bmissing\b|مفقود|失踪|失蹤|行方不明|실종|пропал\w* без|зникл|desaparecid|vermisst|mất tích"
    ),
    "arrêtés": _any(
        r"\barrêté\w*|\binterpell\w+|\barrest\w+|\bdetained\b|اعتقال|اعتقل|توقيف|逮捕|拘留|체포|задержан|затриман",
        r"\bdetenid\w+|festgenommen|\barrestat\w+|bắt giữ",
    ),
    "déplacés": _any(r"\bdéplacé\w*|\bdisplaced\b|نازح|避難|이재민|переселен|desplazad"),
}  # fmt: skip
_AT_LEAST = _any(
    r"au moins|plus d[e']|\bat least\b|\bmore than\b|\bover\b|\bdozens?\b|\bdizaines?\b|على الاقل|اكثر من|ما لا يقل",
    r"至少|超过|超過|以上|少なくとも|超える|최소|이상|не менее|более|щонайменше|понад|al menos|más de|mindestens|almeno|co najmniej|ít nhất|hơn",
)
_WORDS = {
    w: n
    for n, group in {
        1: "un une one an a واحد", 2: "deux two اثنان اثنين", 3: "trois three ثلاثه", 4: "quatre four اربعه",
        5: "cinq five خمسه", 6: "six سته", 7: "sept seven سبعه", 8: "huit eight ثمانيه",
        9: "neuf nine تسعه", 10: "dix ten عشره", 11: "onze eleven", 12: "douze twelve",
        13: "treize thirteen", 14: "quatorze fourteen", 15: "quinze fifteen", 16: "seize sixteen",
        17: "dix-sept seventeen", 18: "dix-huit eighteen", 19: "dix-neuf nineteen",
        20: "vingt twenty عشرون عشرين", 30: "trente thirty ثلاثون ثلاثين", 40: "quarante forty اربعون اربعين",
        50: "cinquante fifty خمسون خمسين", 60: "soixante sixty ستون ستين", 100: "cent hundred مائه مئه",
    }.items()
    for w in group.split()
}  # fmt: skip
_TOKEN = re.compile(r"\d+(?:[.,\u00a0\u202f ]\d{3})+|\d+|[^\W\d_]+(?:-[^\W\d_]+)?", re.U)
_NOT_PEOPLE = re.compile(
    r"^(?:ans?|years?|jours?|days?|heures?|hours?|mois|months?|km|%|سنه|عام|يوم|ساعه|年|月|日|時|歳|岁|년|월|일|시)"
)


def tolls(text: str) -> dict[str, set[int]]:
    """People killed, injured, missing... as {type: numbers}. A number belongs to the closest
    toll word of its clause."""
    folded = _fold(text)
    cues = [(m.start(), m.end(), kind) for kind, p in _TOLL.items() for m in p.finditer(folded)]
    if not cues:
        return {}
    out: dict[str, set[int]] = {}
    for match in _TOKEN.finditer(folded):
        raw = match.group(0)
        value = _WORDS.get(raw) if not raw[0].isdigit() else None
        if raw[0].isdigit():
            found = numbers(raw)
            value = int(max(found)) if found else None
        if not value or raw in ("un", "une", "a", "an", "one"):
            continue
        after = folded[match.end() :].lstrip()
        if _NOT_PEOPLE.match(after) or (1900 <= value <= 2100 and raw.isdigit()):
            continue
        near = min(
            (
                (min(abs(start - match.end()), abs(match.start() - end)), kind)
                for start, end, kind in cues
                if not re.search(
                    r"[.;!?。؛]", folded[min(end, match.end()) : max(start, match.start())]
                )
            ),
            default=None,
        )
        if near and near[0] <= 45:
            out.setdefault(near[1], set()).add(value)
    return out


def _toll_dispute(a: Statement, b: Statement) -> Dispute | None:
    left, right = tolls(a.text), tolls(b.text)
    for kind in left.keys() & right.keys():
        if len(left[kind]) != 1 or len(right[kind]) != 1:
            continue  # partial counts: which one is the total is not certain
        x, y = next(iter(left[kind])), next(iter(right[kind]))
        if x == y:
            continue
        low, high = (a, b) if x < y else (b, a)
        if _AT_LEAST.search(_fold(low.text)):
            continue  # "at least 8" and "27" agree
        if low.at and high.at and high.at - low.at >= TOLL_GROWS:
            continue  # a later, higher toll is an update
        return Dispute("number", f"{x} {kind}", f"{y} {kind}", f"nombre de {kind} différent")
    return None


# --- opposite states and denials ----------------------------------------------------------------

_OPPOSITES: list[tuple[str, re.Pattern[str], str, re.Pattern[str]]] = [
    (name_a, _any(a), name_b, _any(b))
    for name_a, a, name_b, b in (
        ("fermé", r"\bferm(?:é|ée|és|ées|er|e|eture)\b|\bclos(?:ed|es|ure)\b|\bshut\b|مغلق|اغلاق|اغلق|关闭|關閉|封鎖|閉鎖|폐쇄|закрыт|закрит",
         "ouvert", r"\brouv\w+|\bouvert\w*|\br?ouvr\w+|\b(?:re-?)?open(?:ed|s)?\b|مفتوح|اعاده فتح|فتح|开放|開放|重开|再開|개방|открыт|відкрит"),
        ("accepté", r"\baccept\w+|\bapprouv\w+|\bapprov\w+|\bagreed\b|\ba signé|\bsigned\b|وافق|قبل|接受|同意|批准|承認|受け入れ|수용|합의|승인|принял|соглас|погоди",
         "refusé", r"\brefus\w+|\brejet\w+|\brejects?\b|\brejected\b|\bturned down\b|رفض|拒绝|拒絕|拒否|거부|отверг|отказ|відхил|відмов"),
        ("confirmé", r"\bconfirm\w+|\breconn\w+|\backnowledg\w+|\badmit\w*|اكد|اعترف|证实|證實|確認|認めた|확인|인정|подтверд|підтверд",
         "démenti", r"\bdément\w*|\bnie(?:nt)?\b|\bnié\b|\bdeni(?:es|ed|al)\b|\bdeny\b|\brefut\w+|\bréfut\w+|نفي|ينفي|تنفي|否认|否認|부인|опроверг|спросту|desmient|bác bỏ"),
        ("tient", r"\btient\b|\brespect\w*|\bhold(?:s|ing)\b|صامد|سار|维持|維持|유지|соблюда|дотриму",
         "rompu", r"\beffondr\w+|\brompu\w*|\bviol(?:é|ation)\w*|\bcollaps\w+|\bbroken\b|\bviolated\b|انهار|انهيار|خرق|انتهاك|破裂|崩壊|파기|결렬|сорва|наруш|поруш"),
        ("hausse", r"\baugment\w+|\ben hausse\b|\bprogress\w+|\brelev\w+|\brose\b|\brises?\b|\bincreas\w+|\braised\b|ارتفع|ارتفاع|رفع|上升|上涨|上昇|増加|상승|증가|вырос|зрос",
         "baisse", r"\bbaiss\w+|\bdiminu\w+|\brecul\w+|\bfell\b|\bfalls?\b|\bdrop\w*|\bdecreas\w+|\bcut\b|انخفض|انخفاض|تراجع|خفض|下降|下跌|下落|減少|하락|감소|снизи|упал|знизи"),
        ("libéré", r"\blibér\w+|\breleas\w+|\bfreed\b|افرج|الافراج|اطلاق سراح|获释|釋放|释放|釈放|석방|освобо|звільн",
         "détenu", r"\bdétenu\w*|\bdétention\b|\bemprisonn\w+|\bdetain\w*|\bin custody\b|\bjailed\b|\bheld\b|محتجز|معتقل|拘押|拘束|구금|под стражей|утриму"),
        ("coupable", r"\bcondamné\w*|\bcoupable\w*|\bconvicted\b|\bguilty\b|\bsentenced\b|ادان|حكم علي|有罪|유죄|виновн|винн",
         "acquitté", r"\bacquitt\w+|\bblanchi\b|\bcleared\b|\bnot guilty\b|برا[ءت]|تبرئه|无罪|無罪|무죄|оправда|виправда"),
        ("retrait", r"\bretir\w+|\bretrait\b|\bwithdr\w+|\bpull\w* out\b|انسحب|انسحاب|撤退|撤军|撤軍|撤収|철수|вывод\w* войск|отвод",
         "maintien", r"\brest\w+ en place|\bmaintien\w*|\bremains?\b|\bstay\w*|يبقي|باقيه|ستبقي|留守|駐留|주둔|остан"),
        ("vivant", r"\bvivant\w*|\ben vie\b|\bsurvécu\b|\balive\b|\bsurvived\b|على قيد الحياه|نجا|生存|생존|жив(?:а|ы)?\b",
         "mort", r"\best mort\b|\bdécédé\w*|\bis dead\b|\bwas killed\b|توفي|مقتل|去世|死去|별세|погиб|загинул"),
        ("démission", r"\bdémission\w*|\bresign\w*|\bstep\w* down\b|استقال|辞职|辭職|辞任|사임|отставк|відставк",
         "reste", r"\brest(?:e|era)\b[^.]{0,20}(?:poste|fonction)|\bremains? in (?:office|post)\b|باق في منصبه|留任|続投|유임"),
    )
]  # fmt: skip
_NEGATION = _any(
    r"\bn(?:e |')\S+(?: \S+)? (?:pas|plus|jamais|aucun)|\bne (?:pas|plus)\b|\bpas d[e'](?!\s*calais)|\baucun\w*\b|\bsans\b",
    r"\bnot\b|\bno\b|n't\b|\bnever\b|\bnone\b|(?<!\w)(?:لم|لن|ليس|ليست|لا|لا يوجد|عدم|دون)(?!\w)",
    r"没有|沒有|并未|並未|未(?=[能曾经])|不(?=[会會是同接])|ない|なかった|ません|않|못했|없다|아니|\bне\b|\bнет\b|\bні\b",
    r"\bnicht\b|\bkein\w*|\bnon\b|\bnie\b(?= \w)|\bkhông\b|\bchưa\b",
)
_CONTROL = _any(
    r"\bcontrôl\w+|\btien(?:t|nent) (?:la|le)|\bcontrols?\b|\bholds?\b|\bcaptur\w+|\bseiz\w+|\bs'empar\w+|\bretaken\b|\brepris\w*",
    r"يسيطر|تسيطر|سيطر|سيطره|استعاد|控制|占领|佔領|制圧|掌握|장악|점령|контролир|контролю|захват|захопи",
)  # fmt: skip
_DAYS = [
    _any(p)
    for p in (
        r"\blundi\b|\bmonday\b|الاثنين|周一|週一|月曜|월요일|понедельник|понеділ",
        r"\bmardi\b|\btuesday\b|الثلاثاء|周二|週二|火曜|화요일|вторник|вівтор",
        r"\bmercredi\b|\bwednesday\b|الاربعاء|周三|週三|水曜|수요일|сред[ау]\b|серед[ау]\b",
        r"\bjeudi\b|\bthursday\b|الخميس|周四|週四|木曜|목요일|четверг|четвер",
        r"\bvendredi\b|\bfriday\b|الجمعه|周五|週五|金曜|금요일|пятниц|п'ятниц",
        r"\bsamedi\b|\bsaturday\b|السبت|周六|週六|土曜|토요일|суббот|субот",
        r"\bdimanche\b|\bsunday\b|(?<!\w)الاحد|周日|週日|日曜|일요일|воскресен|неділ",
    )
]
_DAY_NAMES = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{3,}", _fold(text))}


def _opposite(a: str, b: str) -> tuple[bool, Dispute | None]:
    """(whether both statements take a side on the same question, their disagreement)."""
    neg_a, neg_b = bool(_NEGATION.search(a)), bool(_NEGATION.search(b))
    for name_x, x, name_y, y in _OPPOSITES:
        ax, ay, bx, by = (bool(p.search(t)) for t, p in ((a, x), (a, y), (b, x), (b, y)))
        if ax == ay or bx == by:  # neither state, or both: nothing to conclude
            continue
        left, right = (name_x if ax else name_y), (name_x if bx else name_y)
        if (left != right) != (neg_a != neg_b):  # "not closed" and "open" agree
            shown = [f"non {n}" if neg else n for n, neg in ((left, neg_a), (right, neg_b))]
            kind: Kind = "opposite" if left != right else "negation"
            reason = f"« {shown[0]} » contre « {shown[1]} »"
            return True, Dispute(kind, shown[0], shown[1], reason)
        return True, None
    return False, None


def _far(a: tuple[float, float] | None, b: tuple[float, float] | None) -> bool:
    if a is None or b is None:
        return False
    from synoesis.enrich.events import haversine_km

    return haversine_km(a[1], a[0], b[1], b[0]) > 60


def _same_name(a: str, b: str) -> bool:
    x, y = _words(a), _words(b)
    return bool(x and y and (x <= y or y <= x))


def compare(a: Statement, b: Statement, similarity: float) -> Dispute | None:
    """The first disagreement found, or None. `similarity` is the cosine of the vectors."""
    if a.text.strip() == b.text.strip():
        return None
    left, right = _fold(a.text), _fold(b.text)
    words_a, words_b = _words(left), _words(right)
    fewest = min(len(words_a), len(words_b))
    overlap = len(words_a & words_b) / fewest if fewest >= 3 else 0.0
    # Two opposite statements are further apart than two similar ones: shared words count too.
    if similarity < SAME_SUBJECT and overlap < 0.6:
        return None
    if found := _toll_dispute(a, b):
        return found
    settled, found = _opposite(left, right)
    if settled:
        return found
    if bool(_NEGATION.search(left)) != bool(_NEGATION.search(right)) and overlap >= 0.6:
        denied = _NEGATION.search(left) is not None
        return Dispute(
            "negation", "nié" if denied else "affirmé", "affirmé" if denied else "nié",
            "l'un affirme ce que l'autre nie",
        )  # fmt: skip
    if similarity < SAME_ACTION and overlap < 0.6:
        return None
    if found := _roles(a, b, left, right):
        return found
    days = [{i for i, p in enumerate(_DAYS) if p.search(t)} for t in (left, right)]
    near = not (a.at and b.at) or abs(a.at - b.at) <= timedelta(days=3)
    if near and len(days[0]) == len(days[1]) == 1 and days[0] != days[1]:
        x, y = (_DAY_NAMES[next(iter(d))] for d in days)
        return Dispute("date", x, y, "jour différent")
    if a.place and b.place and not _same_name(a.place, b.place) and _far(a.lonlat, b.lonlat):
        return Dispute("place", a.place, b.place, "lieu différent")
    return None


def _roles(a: Statement, b: Statement, left: str, right: str) -> Dispute | None:
    """The same place held by two actors, or an action whose actor and target are swapped."""
    if a.language != b.language:  # names are only comparable within one language
        return None
    x, y = _CONTROL.search(left), _CONTROL.search(right)
    if x and y:
        before = [left[: x.start()].strip(), right[: y.start()].strip()]
        after = [left[x.end() :], right[y.end() :]]
        other_actor = all(before) and not (_words(before[0]) & _words(before[1]))
        if other_actor and _words(after[0]) & _words(after[1]):
            return Dispute("role", before[0][-60:], before[1][-60:], "acteur différent")
    named = a.subject and a.object and b.subject and b.object
    if named and _same_name(a.subject, b.object) and _same_name(a.object, b.subject):
        return Dispute("role", a.subject, b.subject, "auteur et cible inversés")
    return None

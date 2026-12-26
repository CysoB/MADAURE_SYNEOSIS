"""Claims read without a language model: sentences of the document, quoted word for word.

A sentence is kept when it holds an event trigger of the taxonomy and an entity or a country.
The attribution ("selon", "according to", "قال"...) says who speaks. Nothing is rewritten:
the text of the claim is the sentence itself, its status is `reported_claim` and nothing else.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from synoesis.core.geo import detect_countries
from synoesis.enrich.claims import (
    ChunkInput,
    ExtractedClaim,
    ExtractionResult,
    ValidClaim,
)
from synoesis.processing.mt import base

METHOD = "extractive-v3"
PER_DOCUMENT = 3
MIN_CHARS, MAX_CHARS = 25, 400

# Triggers in order of precedence. Endings are left open (\w*), beginnings are closed.
_LATIN: dict[str, str] = {
    "natural_disaster": (
        r"séismes?|tremblements? de terre|inondation\w*|incendies?|ouragan\w*|cyclone\w*|sécheresse|éruption\w*|"
        r"crues?|glissements? de terrain|earthquake\w*|flood\w*|wildfires?|hurricane\w*|typhoon\w*|"
        r"drought\w*|eruption\w*|landslide\w*|storms?|erdbeben|überschwemmung\w*|terremoto\w*|inundaci\w+|"
        r"alluvion\w*|trzęsieni\w+|powód[zź]\w*|powodzi\w*|động đất|lũ lụt|bão số|sạt lở"
    ),
    "political_violence": (
        r"attaqu\w+|attentat\w*|explosion\w*|frapp\w+ (?:aérienne|de drone)\w*|bombard\w+|tu(?:é|és|ée|ées)|"
        r"assassin\w+|affrontement\w*|combats?|jihadistes?|terrorist\w+|embuscade|raids?|otages?|enlèvement\w*|"
        r"attack\w*|killed|kills|airstrikes?|strikes? (?:on|kill\w*|hit\w*)|bomb\w*|shell(?:ed|ing)|clash\w*|"
        r"gunm[ae]n|militants?|ambush\w*|hostages?|kidnap\w*|"
        r"angriff\w*|anschlag\w*|getötet|ataqu\w+|atentado\w*|muert[oa]s|attacc\w+|uccis[oiae]|atak\w*|zabit\w*|"
        r"tấn công|thiệt mạng|không kích|đánh bom"
    ),
    "accident": (
        r"accidents?|collision\w*|déraill\w+|naufrag\w+|crash\w*|effondrement\w*|derail\w+|capsiz\w+|"
        r"collaps\w+|unfall|accidente\w*|incidente|wypad\w+|tai nạn"
    ),
    "protest": (
        r"manifest(?:ation|ant|er|ent|é)\w*|grèves?|grévist\w+|émeut\w*|sit-in|protest\w*|demonstrat\w+|"
        r"strik(?:e|es|ing) (?:over|by|workers)|walkout\w*|riot\w*|rall(?:y|ied|ies)|streik\w*|huelga\w*|"
        r"sciopero\w*|strajk\w*|biểu tình|đình công"
    ),
    "cyber": (
        r"cyberattaqu\w+|cyberattack\w*|pirat(?:age|é|ée|és)|hack\w+|ransomware|rançongiciel\w*|data breach\w*|"
        r"fuite de données|tấn công mạng|ciberataque\w*|hakerz\w*"
    ),
    "defense": (
        r"missiles?|exercices? militaires?|troupes? (?:russes?|ukrainiennes?|françaises?|américaines?|israéliennes?|étrangères?|de l'armée)|soldats?|drones?|armements?|frégates?|forces armées|armée|"
        r"military|troops|warships?|warplanes?|fighter jets?|navy|army|weapons?|deploy\w*|bundeswehr|"
        r"ejército|esercito|wojsk\w*|tên lửa|quân đội|tập trận"
    ),
    "diplomacy": (
        r"rencontr\w+|s'entretien\w*|entretien\w* avec|reçoit|visite officielle|sommet\w*|négociat\w+|pourparlers|"
        r"cessez-le-feu|sanctions?|ambassadeur\w*|diplomat\w*|accord\w*|traité\w*|résolution de l'onu|"
        r"summit|talks|negotiat\w+|cease-?fire|ambassador\w*|treaty|agreement\w*|foreign minister\w*|"
        r"state visit|bilateral|gipfel\w*|außenminister\w*|cumbre|negociaci\w+|vertice|szczyt\w*|"
        r"hội đàm|đàm phán|thỏa thuận|ngoại trưởng|hội nghị thượng đỉnh"
    ),
    "justice": (
        r"condamn(?:é|ée|és|ées|ation)|arrêt(?:é|ée|és|ées|ations?)|interpell\w+|tribunal|procès|enquête\w*|"
        r"mis en examen|incarcér\w+|saisi(?:e|es|s)? de|sentenced|arrest\w*|convict\w+|court(?! terme)|trial|indict\w*|"
        r"investigat\w+|charged with|jailed|verurteilt|festgenommen|detenid\w+|arrestat\w+|sąd\w*|aresztowan\w*|"
        r"bắt giữ|khởi tố|tòa án"
    ),
    "domestic_politics": (
        r"élection\w*|scrutin\w*|référendum\w*|remaniement\w*|démission\w*|"
        r"décret\w*|projet de loi|conseil des ministres|nomm(?:é|ée|és)|election\w*|"
        r"vote[sd]?|referendum\w*|resign\w*|appoint\w+|draft bill|wahl\w*|"
        r"elecci\w+|elezion\w+|wybor\w+|bầu cử"
    ),
    "energy": (
        r"pétrol\w+|gaz naturel|gazoduc\w*|oléoduc\w*|barils?|opep|électricité|centrale nucléaire|hydrogène|"
        r"oil|gas pipeline|pipeline\w*|opec|nuclear plant|power plant|blackout|lng|gnl|erdgas|petróleo|"
        r"petrolio|dầu khí|điện hạt nhân"
    ),
    "economy": (
        r"inflation|croissance|investi\w+|export\w*|import(?:s|ations?)|budget\w*|banque centrale|chômage|"
        r"dette|contrat\w*|tarif\w*|growth|invest\w+|central bank|unemployment|debt|tariffs?|gdp|"
        r"xuất khẩu|đầu tư"
    ),
    "health": (
        r"épidémi\w+|choléra|vaccin\w*|hôpit\w+|virus|epidemic\w*|outbreak\w*|cholera|vaccin\w+|hospital\w*|"
        r"dịch bệnh|epidemia\w*"
    ),
}
_ARABIC: dict[str, str] = {
    "natural_disaster": "زلزال|هزة ارضية|فيضان|السيول|سيول جارفة|اعصار|حرائق|حريق|جفاف|انزلاق ترب",
    "political_violence": (
        "هجوم|هجمات|انفجار|تفجير|قصف|غارة|غارات|مقتل|قتلى|قتيل|اشتباك|مسلح|ارهاب|رهائن|اغتيال|استشهاد|(?<!ساحة ال)شهداء|اختطاف|برصاص|بالرصاص"
    ),
    "accident": "حادث(?!ة)|تصادم|غرق|تحطم|انهيار مبنى|انقلاب شاحن",
    "protest": "احتجاج|تظاهر|مظاهر|اضراب|اعتصام|وقفة احتجاجية",
    "cyber": "هجوم سيبراني|هجمات سيبرانية|اختراق|قرصنة",
    "defense": "صاروخ|صواريخ|مناورات|الجيش|القوات المسلحة|طائرات? مسيرة|طائرات مسيرة|بارجة|عسكري",
    "diplomacy": (
        "يستقبل|استقبل|يبحث|بحث مع|مباحثات|محادثات|مفاوضات|قمة|اتفاق|هدنة|وقف اطلاق النار|عقوبات|سفير|وزير الخارجية"
    ),
    "justice": "محكمة|حكم على|اعتقال|توقيف|القبض على|تحقيق|محاكمة|السجن|ضبط",
    "domestic_politics": "انتخابات|مجلس الوزراء|استقالة|مرسوم|تعيين|استفتاء|مشروع قانون",
    "energy": "النفط|الغاز|كهرباء|محطة نووية|اوبك|انبوب",
    "economy": "التضخم|استثمار|صادرات|واردات|الميزانية|البنك المركزي|البطالة|رسوم جمركية",
    "health": "وباء|كوليرا|لقاح|مستشفى|فيروس",
}
_CJK: dict[str, str] = {
    "natural_disaster": "地震|洪水|台风|颱風|山火|干旱|台風|豪雨|噴火|津波|지진|홍수|태풍|산불|폭우",
    "political_violence": (
        "袭击|襲擊|爆炸|空袭|空襲|恐怖|枪击|槍擊|交火|遇难|攻撃|爆発|テロ|銃撃|戦闘|空爆|공격|폭발|공습|테러|총격|교전|사망"
    ),
    "accident": "事故|坠毁|墜毀|翻车|脱线|脱線|衝突|墜落|사고|추락|침몰",
    "protest": "抗议|抗議|示威|罢工|罷工|デモ|ストライキ|시위|집회|파업",
    "cyber": "网络攻击|網路攻擊|黑客|駭客|サイバー攻撃|不正アクセス|해킹|사이버",
    "defense": (
        "导弹|飛彈|军演|軍演|演习|演習|解放军|解放軍|军机|軍機|共機|军舰|軍艦|ミサイル|自衛隊|防衛|미사일|군사|훈련|국방|무기"
    ),
    "diplomacy": (
        "会见|會見|会谈|會談|峰会|峰會|制裁|停火|协议|協議|外交部|访问|訪問|首脳|外相|合意|停戦|정상회담|회담|제재|휴전|협정|외교|방문"
    ),
    "justice": "逮捕|判处|判刑|法院|起诉|起訴|调查|検察|判決|容疑|체포|기소|법원|재판|수사|검찰",
    "domestic_politics": "选举|選舉|辞职|辭職|選挙|内閣改造|辞任|法案|선거|사임|개각|법안",
    "energy": "石油|天然气|核电|核電|电网|原油|原発|電力|석유|가스|원전|전력",
    "economy": "关税|關稅|出口|通胀|央行|投资|投資|関税|輸出|日銀|관세|수출|물가|투자",
    "health": "疫情|疫苗|医院|醫院|感染|ワクチン|病院|전염병|백신|감염",
}
_CYRILLIC: dict[str, str] = {
    "natural_disaster": r"землетрясени\w*|землетрус\w*|наводнени\w*|пове[нн]\w*|ураган\w*|пожар\w*|пожеж\w*",
    "political_violence": (
        r"атак\w*|удар\w*|обстрел\w*|обстріл\w*|взрыв\w*|вибух\w*|погиб\w*|загин\w*|теракт\w*|убит\w*|вбит\w*"
    ),
    "accident": r"авари\w*|аварі\w*|крушени\w*|дтп|катастроф\w*",
    "protest": r"протест\w*|митинг\w*|мітинг\w*|забастовк\w*|страйк\w*",
    "cyber": r"кибератак\w*|кібератак\w*|хакер\w*",
    "defense": r"ракет\w*|беспилотник\w*|безпілотник\w*|дрон\w*|войск\w*|військ\w*|минобороны|міноборони|учени[ея]\w*|всу|зсу",
    "diplomacy": r"переговор\w*|встреч\w*|зустріч\w*|саммит\w*|саміт\w*|санкци\w*|санкці\w*|перемири\w*|перемир\w*|мид|посол\w*",
    "justice": r"суд(?:а|у|ы|ом|е|і|ов\w*|ять|или|ья|ьи|дя|ді)?|арест\w*|арешт\w*|задержа\w*|затрима\w*|приговор\w*|вирок\w*|уголовн\w*",
    "domestic_politics": r"выбор\w*|вибор\w*|госдум\w*|верховн\w* рад\w*|указ\w*|отставк\w*|відставк\w*",
    "energy": r"нефт\w*|нафт\w*|газопровод\w*|аэс|аес|электроэнерг\w*|електроенерг\w*",
    "economy": r"инфляци\w*|інфляці\w*|экспорт\w*|експорт\w*|бюджет\w*|центробанк\w*|нбу|тариф\w*",
    "health": r"эпидеми\w*|епідемі\w*|вакцин\w*|больниц\w*|лікарн\w*",
}  # fmt: skip


def _compile(groups: dict[str, str], template: str) -> list[tuple[str, re.Pattern[str]]]:
    return [(name, re.compile(template.format(body), re.I)) for name, body in groups.items()]


_BY_SCRIPT = {
    "latin": _compile(_LATIN, r"(?<!\w)(?:{})(?!\w)"),
    # Arabic takes its article and prepositions as prefixes, its plurals as suffixes.
    "arabic": _compile(_ARABIC, r"(?<!\w)(?:[وف]?(?:[بك]?(?:ال)?|لل?))?(?:{})\w{{0,4}}(?!\w)"),
    "cjk": _compile(_CJK, "(?:{})"),
    "cyrillic": _compile(_CYRILLIC, r"(?<!\w)(?:{})(?!\w)"),
}
# Read before the others: words that would otherwise fall in a neighbouring category.
_FIRST = {
    "latin": _compile(
        {
            "cyber": _LATIN["cyber"]
            + r"|attaques? informatiques?|ataques? (?:inform[aá]ticos?|cibern[eé]ticos?)",
            # An explosion in a mine or a factory is an accident until someone claims it.
            "accident": r"explosion\w*(?=[^.]{0,80}\b(?:mines?|usines?|factory|plant|gaz|gas)\b)|"
            r"(?:workers|miners) [^.]{0,40}trapped|mineurs? (?:bloqués?|piégés?)|mineros? atrapados?",
            "economy": r"bourses?|cac 40|wall street|stock markets?|shares",
            "diplomacy": r"chefs d['’][EÉ]tats?|heads of state|jefes de estado|capi di stato|"
            r"(?:summon|convo|einbestell|wezwa)\w* [^.]{0,30}?(?:ambass|embaj|botschafter|ambasador)\w*|"
            r"prisoner (?:swap|exchange)s?|échanges? de prisonniers|(?:canje|intercambio) de prisioneros|"
            r"condemn(?:s|ed)|hits out at|condamnent?|condenan?|condannan?|verurteilt den",
            "justice": r"procès|on trial|life sentence|perpétuité|cadena perpetua|juicio contra|"
            r"ergastolo|lebenslang\w*|dożywoci\w*",
            "defense": r"(?:producción|production|producing|produzione|Produktion) (?:of |de |di |von )?"
            r"(?:drones?|missiles?|misiles?|Drohnen)|(?:down(?:s|ed)|shot down|abat(?:tu|tent)|derrib\w+|"
            r"abbattut\w+|zestrzel\w+)(?=[^.]{0,40}\b(?:drones?|missiles?|misiles?|missili|dron\w*|rakiet\w*))",
            "society": r"dialogue social|syndica\w+|sindicat\w+|sindacat\w+|gewerkschaft\w*",
        },
        r"(?<!\w)(?:{})(?!\w)",
    ),
    "arabic": _compile(
        {"diplomacy": "استدعاء السفير|استدعت السفير|تبادل الاسرى", "cyber": r"هجوم\w* \w*الكتروني\w*|الهجمات الالكترونية|سيبراني", "economy": "الاسهم|اسهم|البورصة"},
        r"(?<!\w)(?:[وف]?(?:[بك]?(?:ال)?|لل?))?(?:{})\w{{0,4}}(?!\w)",
    ),
    "cjk": _compile({"cyber": _CJK["cyber"], "economy": "股市|股价|股價|株価|日経平均|증시|주가|코스피"}, "(?:{})"),
    "cyrillic": _compile(
        {
            "cyber": _CYRILLIC["cyber"], "accident": r"взрыв\w* газа|вибух\w* газу",
            "diplomacy": r"викликал\w+ посл\w+|вызвал\w+ посл\w+|обмін\w* (?:полонен\w+|\W?всіх на всіх)|"
            r"обмен\w* (?:пленн\w+|\W?всех на всех)|осудил\w*|засудил\w*",
            "defense": r"(?:збит\w+|сбит\w+)(?=[^.]{0,60}(?:ракет|дрон|об.єкт|объект))|"
            r"(?:ракет\w*|дрон\w*|об.єкт\w*|объект\w*)(?=[^.]{0,40}(?:збит|сбит))",
        }, r"(?<!\w)(?:{})(?!\w)"),
}  # fmt: skip
# Everyday words of these subjects also appear in sentences where nothing happens.
_WEAK = {"economy", "energy", "health", "defense"}
_FIGURE = re.compile(r"(?<!\d)(?!(?:19|20)\d\d(?!\d))\d+")
_YEAR = re.compile(r"(?<!\d)(1\d{3}|20\d\d)(?!\d)")
SURE, UNLIKELY = 0.5, 0.25  # set on the labelled sentences of the `extractive` suite
Judge = Callable[[list[str]], Sequence[Mapping[str, float]]]
_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06ff]")
_CJK_SCRIPT = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_CYRILLIC_SCRIPT = re.compile(r"[\u0400-\u04ff]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا"})  # one character for one: offsets hold

# Who speaks. `speaker` is the text beside the cue, cut at the first punctuation.
_CUES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p, re.I), side)
    for p, side in (
        (r"\b(?:selon|d'après|d’après|according to|laut|según|secondo|według|theo)\b", "after"),
        (
            r"\b(?:a|ont) (?:déclaré|affirmé|indiqué|annoncé|précisé|assuré|dit|estimé)\w*|\b(?:affirme|déclare|annonce|"
            r"indique|assure|dénonce)(?:nt)?\b|\b(?:said|says|told|announced|claimed|stated|reported|confirmed)\b|"
            r"\b(?:sagte|erklärte|dijo|afirmó|anunció|ha detto|ha dichiarato|powiedział\w*|poinformował\w*|cho biết|tuyên bố)\b",
            "before",
        ),
        (r"(?<!\w)(?:و)?(?:بحسب|حسب|وفقا ل|وفق)", "after"),
        (
            r"(?<!\w)(?:و|ف)?(?:قال|قالت|اعلن|اعلنت|افاد|افادت|اكد|اكدت|صرح|صرحت|اوضح|ذكرت|ذكر)(?!\w)",
            "after",
        ),
        (r"(?:据|據)(?=[^，。]{2,20}(?:报道|報導|報道|消息))", "after"),
        (r"(?:によると|によれば|に よると|에 따르면|에 의하면)", "before"),
        (
            r"(?:宣布|表示|称|稱|指出|發布|发布|と発表|と述べ|と明らかに|밝혔다|전했다|발표했다|말했다)",
            "before",
        ),
        (r"\b(?:по словам|по данным|за словами|за даними)\b", "after"),
        (r"\b(?:сообщ\w+|заяви\w*|повідоми\w*|рассказал\w*)\b", "before"),
    )
]
_STOP = re.compile(r"[,،，、;:؛：.。!?؟\n«»\"“”()\[\]–—]")
# A question or a teaser states nothing.
_NOT_A_STATEMENT = re.compile(
    r"[?？؟]\s*$|^\s*(?:the post|lire aussi|read more|اقرأ أيضا|voir aussi|cartoon|au sommaire|"
    r"live updates?|en direct\s*[:|-]|podcast|chronique|editorial|éditorial|opinion|opinión|analyse\s*:|"
    r"tribune|débat|شاهد|رأي|تحليل)\b|随時更新|隨時更新|最新動態|更新でお伝え|:\s*(?:чего ждать|чего ожидать|що далі)|"
    r"^[^.]{0,60}:\s*(?:la herencia|l['’]héritage|the legacy)\b",
    re.I,
)
# Who speaks is a commentator: an opinion, even when it names an event.
_COMMENT = re.compile(
    r"\b(?:experts?|expertes?|analysts?|analystes?|analistas?|expert[oa]s?|esperti|economist\w*|économistes?|"
    r"experten|analysten|эксперт\w*|экономист\w*|аналитик\w*|експерт\w*|аналітик\w*)\b|(?:ال)?خبير|محلل|"
    r"专家|專家|分析师|分析師|经济师|經濟師|専門家|アナリスト|전문가|애널리스트",
    re.I,
)
# The credit of a photo ends its caption, which describes a picture and not an event.
_CAPTION = re.compile(
    r"(?:Getty|AFP|Reuters|EPA|Anadolu|الأناضول|الاناضول|رويترز|فرانس برس)[^()]{0,20}\)\s*\.?$",
    re.I,
)
_SENTENCE = re.compile(r"[^\n。！？!?؟]+?(?:[。！？!?؟]+|(?<!\b\w)(?<!\d)\.(?=\s|$)|(?=\n)|$)")


@dataclass(frozen=True)
class SentenceSpan:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class EntitySpan:
    chunk_id: str
    text: str
    label: str
    start: int
    end: int


def sentences(text: str) -> list[SentenceSpan]:
    """Sentences as they stand in the text: same characters, with their offsets."""
    out = []
    for match in _SENTENCE.finditer(text):
        raw = match.group(0)
        clean = raw.strip()
        if clean:
            start = match.start() + raw.index(clean)
            out.append(SentenceSpan(clean, start, start + len(clean)))
    return out


def _script(text: str) -> str:
    if _CJK_SCRIPT.search(text):
        return "cjk"
    if _ARABIC_SCRIPT.search(text):
        return "arabic"
    return "cyrillic" if _CYRILLIC_SCRIPT.search(text) else "latin"


def _first(text: str) -> list[tuple[str, re.Pattern[str]]]:
    return _FIRST[_script(text)]


def trigger(text: str) -> tuple[str, str] | None:
    """(category, word) of the first category, in order of precedence, with a trigger."""
    script = _script(text)
    folded = text.translate(_FOLD) if script == "arabic" else text
    for category, pattern in [*_FIRST[script], *_BY_SCRIPT[script]]:
        if match := pattern.search(folded):
            return category, text[match.start() : match.end()]
    return None


# The word is there, the event is not: denied, feared, asked about, or only possible.
_NOT_HAPPENED = re.compile(
    r"\b(?:any|no (?:sign|evidence|indication)s? of(?: an?)?|risks? of(?: an?)?|threats? of(?: an?)?|fears? of|"
    r"(?:possible|potential|future|new|alleged) (?=attacks?|strikes?)|prepar\w+ (?:for|to)|whether|"
    r"aucune?|toute?|éventuel\w*|menaces? d[e'’]|craintes? d[e'’]|risques? d[e'’]|crain\w+ (?:une?|de)|"
    r"inquiétude d[e'’]|(?:de )?nouvelles(?= attaques)|se préparer à|"
    r"cualquier|ning[uú]n\w*|(?:indicios|riesgos?|amenazas?|posibles?|temor(?:es)?)(?: de)?(?: un[ao]?)?|"
    r"qualsiasi|nessun\w*|(?:rischio|minaccia|timori) di|non (?:\w+ ){0,3}(?:un|uno|una)|"
    r"kein\w*|möglich\w*|drohend\w*|żadn\w+|możliw\w+|"
    r"(?:чи|ли|якщо|если|возможн\w+|можлив\w+|угроз\w+|загроз\w+|причетн\w+[^.]{0,12}до|причастн\w+[^.]{0,12}к|"
    r"стоїть[^.]{0,20}за|стоит[^.]{0,20}за|будь-як\w+|люб\w+)|"
    r"nguy cơ|chuẩn bị|bất kỳ)\s*(?:[\w'’-]+\s+){0,2}$|(?:أي|احتمال|خطر|مخاوف من|تهديد بشن|ادعاء [^.]{0,14}شن)\s*$",
    re.I,
)
# A lasting trend or a comment, outside a headline: nothing dated happens.
_TREND = re.compile(
    r"ces derni(?:ères|ers) (?:semaines|mois|années)|se multiplient|de plus en plus|n[’'e]\w* plus |"
    r"in recent (?:weeks|months|years)|no longer|increasingly|últim[oa]s (?:semanas|meses|años)|cada vez más|"
    r"negli ultimi (?:mesi|anni)|in den letzten (?:Wochen|Monaten|Jahren)|все чаще|дедалі|"
    r"بعد عام على|لم تعد|خلال السنوات|近年来|近年來|近年|最近几年|최근 몇 년",
    re.I,
)


def happened(text: str, word: str, category: str, headline: bool = False) -> bool:
    """Does the sentence say that it took place? Only for what strikes: an agreement that is
    feared or a possible law is news in itself."""
    if (not headline and _TREND.search(text)) or _COMMENT.search(text):
        return False
    if category not in ("political_violence", "accident", "cyber", "natural_disaster"):
        return True
    before = text[: max(0, text.find(word))][-60:]
    return not _NOT_HAPPENED.search(before)


def states_something(text: str, category: str, headline: bool = False) -> bool:
    """False for a photo caption, and for a general remark on a subject: neither the headline,
    nor a figure, nor someone speaking."""
    if _CAPTION.search(text):
        return False
    return category not in _WEAK or headline or bool(_FIGURE.search(text) or attribution(text))


def settle(
    text: str, category: str, probabilities: Mapping[str, float], headline: bool = False
) -> str | None:
    """Category kept after the local classifier has read the sentence, None when nothing seems
    to happen. One word is a weak clue: the classifier corrects it when it is sure, and the
    sentence is left out when it sees neither that subject nor another one clearly."""
    if not headline and any(int(y) < date.today().year - 1 for y in _YEAR.findall(text)):
        return None  # a reminder of the past, not an event of the day
    if not probabilities or any(p.search(text.translate(_FOLD)) for _, p in _first(text)):
        return category
    best = max(probabilities, key=lambda k: probabilities[k])
    if probabilities[best] >= SURE:
        return None if best == "other" else best
    return category if probabilities.get(category, 0.0) >= UNLIKELY else None


def attribution(text: str) -> tuple[str, str] | None:
    """(speaker, cue) when the sentence says who asserts it."""
    folded = text.translate(_FOLD)
    for pattern, side in _CUES:
        match = pattern.search(folded)
        if match is None:
            continue
        if side == "after":
            rest = text[match.end() :].lstrip()
            speaker = _STOP.split(rest, maxsplit=1)[0]
        else:
            speaker = _STOP.split(text[: match.start()])[-1]
            if _CJK_SCRIPT.search(speaker):  # the topic comes first: 首相は…と述べた
                speaker = re.split(r"[はが은는이가]", speaker, maxsplit=1)[0]
        words = speaker.split()
        speaker = " ".join(words[:8]).strip()[:200]
        if len(speaker) >= 2:
            return speaker, match.group(0).strip()
    return None


def _entities(
    sentence: SentenceSpan, chunk_id: str, spans: Sequence[EntitySpan]
) -> list[EntitySpan]:
    inside = [
        s
        for s in spans
        if s.chunk_id == chunk_id and s.start >= sentence.start and s.end <= sentence.end
    ]
    return sorted(inside, key=lambda s: s.start)


def extract(
    title: str,
    language: str | None,
    chunks: Sequence[ChunkInput],
    spans: Sequence[EntitySpan],
    limit: int = PER_DOCUMENT,
    judge: Judge | None = None,
) -> ExtractionResult:
    """Up to `limit` claims: the headline first, then the sentences with the most entities."""
    cjk = base(language) in ("zh", "zh-hant", "ja", "ko")
    shortest = 8 if cjk else MIN_CHARS
    seen: set[str] = set()
    found: list[tuple[float, int, ValidClaim]] = []
    order = 0
    for chunk in chunks:
        for sentence in sentences(chunk.text):
            order += 1
            quote = sentence.text[:MAX_CHARS]
            key = quote.casefold()
            if len(quote) < shortest or key in seen or _NOT_A_STATEMENT.search(quote):
                continue
            seen.add(key)
            hit = trigger(quote)
            if hit is None:
                continue
            headline = quote.strip() == title.strip()
            if not states_something(quote, hit[0], headline) or not happened(
                quote, hit[1], hit[0], headline
            ):
                continue
            entities = [s for s in _entities(sentence, chunk.chunk_id, spans) if s.label != "event"]
            if not entities and not detect_countries(quote):
                continue
            category, word = hit
            said = attribution(quote)
            actors = [s for s in entities if s.label not in ("location", "country", "city")]
            places = [s for s in entities if s.label in ("location", "country", "city")]
            named = actors or entities
            subject = said[0] if said else named[0].text if named else quote[:200]
            other = next((s.text for s in named if s.text != subject), None) if not said else None
            claim = ExtractedClaim(
                subject=subject[:200],
                predicate=(said[1] if said else word)[:120],
                object=other[:200] if other else None,
                place=places[0].text[:120] if places else None,
                quote=quote,
                chunk_id=chunk.chunk_id,
                category=category,
            )
            score = 3 * headline + min(len(entities), 4) + 0.5 * bool(said) - order * 0.1
            found.append((score, order, ValidClaim(claim, None, None)))
    # The classifier reads a few candidates only, best first.
    best = sorted(found, key=lambda f: -f[0])[: 2 * limit if judge else limit]
    if judge and best:
        kept = []
        for row, read in zip(best, judge([c.claim.quote for _, _, c in best]), strict=True):
            claim = row[2].claim
            headline = claim.quote.strip() == title.strip()
            settled = settle(claim.quote, claim.category, read, headline)
            if settled:
                claim.category = settled  # type: ignore[assignment]
                kept.append(row)
        best = kept[:limit]
    return ExtractionResult(
        [claim for _, _, claim in sorted(best, key=lambda f: f[1])], [], cached=False, model=METHOD
    )

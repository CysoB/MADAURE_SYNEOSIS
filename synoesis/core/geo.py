"""Country-level gazetteer (v0.1 geocoding seed, derived from APP_NEWS map_geography.py).

Maps country names (EN/FR/JA/AR; completed by `countries.txt`) and main cities (`cities.txt`)
to ISO 3166-1 alpha-2 codes
and centroids. City-level geocoding uses GeoNames (`enrich/gazetteer.py`).
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from synoesis.core.geo_scripts import countries_in
from synoesis.processing.arabic import LETTERS, has_arabic, normalize_arabic

# ISO2 | lat | lon | aliases (comma separated, EN, FR, JA)
_TABLE = """
AF|33.94|67.71|afghanistan,アフガニスタン
DZ|28.03|1.66|algeria,algérie,アルジェリア
AR|-38.42|-63.62|argentina,argentine,アルゼンチン
AU|-25.27|133.78|australia,australie,オーストラリア
AT|47.52|14.55|austria,autriche,オーストリア
BH|26.07|50.56|bahrain,bahreïn
BD|23.69|90.36|bangladesh,バングラデシュ
BE|50.50|4.47|belgium,belgique,ベルギー
BJ|9.31|2.32|benin,bénin
BR|-14.24|-51.93|brazil,brésil,ブラジル
BF|12.24|-1.56|burkina faso
CM|7.37|12.35|cameroon,cameroun
CA|56.13|-106.35|canada,カナダ
CF|6.61|20.94|central african republic,centrafrique
TD|15.45|18.73|chad,tchad
CN|35.86|104.20|china,chine,中国
CO|4.57|-74.30|colombia,colombie
CD|-4.04|21.76|democratic republic of the congo,dr congo,rdc,rd congo
CU|21.52|-77.78|cuba
DK|56.26|9.50|denmark,danemark
EG|26.82|30.80|egypt,égypte,エジプト
ER|15.18|39.78|eritrea,érythrée
ET|9.15|40.49|ethiopia,éthiopie,エチオピア
FI|61.92|25.75|finland,finlande
FR|46.23|2.21|france,フランス
DE|51.17|10.45|germany,allemagne,ドイツ
GH|7.95|-1.02|ghana
GR|39.07|21.82|greece,grèce,ギリシャ
GN|9.95|-9.70|guinea,guinée
HT|18.97|-72.29|haiti,haïti
IN|20.59|78.96|india,inde,インド
ID|-0.79|113.92|indonesia,indonésie,インドネシア
IR|32.43|53.69|iran,イラン
IQ|33.22|43.68|iraq,irak,イラク
IE|53.41|-8.24|ireland,irlande
IL|31.05|34.85|israel,israël,イスラエル
IT|41.87|12.57|italy,italie,イタリア
CI|7.54|-5.55|ivory coast,côte d'ivoire
JP|36.20|138.25|japan,japon,日本
JO|30.59|36.24|jordan,jordanie
KZ|48.02|66.92|kazakhstan
KE|-0.02|37.91|kenya
KW|29.31|47.48|kuwait,koweït
LB|33.85|35.86|lebanon,liban,レバノン
LY|26.34|17.23|libya,libye,リビア
ML|17.57|-4.00|mali,マリ
MR|21.01|-10.94|mauritania,mauritanie
MX|23.63|-102.55|mexico,mexique,メキシコ
MA|31.79|-7.09|morocco,maroc,モロッコ
MZ|-18.67|35.53|mozambique
MM|21.91|95.96|myanmar,birmanie,ミャンマー
NL|52.13|5.29|netherlands,pays-bas,オランダ
NE|17.61|8.08|niger,ニジェール
NG|9.08|8.68|nigeria,ナイジェリア
KP|40.34|127.51|north korea,corée du nord,北朝鮮
NO|60.47|8.47|norway,norvège
OM|21.47|55.98|oman
PK|30.38|69.35|pakistan,パキスタン
PS|31.95|35.23|palestine,gaza,cisjordanie,west bank,パレスチナ,ガザ
PE|-9.19|-75.02|peru,pérou
PH|12.88|121.77|philippines,フィリピン
PL|51.92|19.15|poland,pologne,ポーランド
PT|39.40|-8.22|portugal
QA|25.35|51.18|qatar,カタール
RO|45.94|24.97|romania,roumanie
RU|61.52|105.32|russia,russie,ロシア
RW|-1.94|29.87|rwanda
SA|23.89|45.08|saudi arabia,arabie saoudite,サウジアラビア
SN|14.50|-14.45|senegal,sénégal
SG|1.35|103.82|singapore,singapour,シンガポール
SO|5.15|46.20|somalia,somalie,ソマリア
ZA|-30.56|22.94|south africa,afrique du sud,南アフリカ
KR|35.91|127.77|south korea,corée du sud,韓国
SS|6.88|31.31|south sudan,soudan du sud
ES|40.46|-3.75|spain,espagne,スペイン
SD|12.86|30.22|sudan,soudan,スーダン
SE|60.13|18.64|sweden,suède
CH|46.82|8.23|switzerland,suisse,スイス
SY|34.80|38.99|syria,syrie,シリア
TW|23.70|120.96|taiwan,taïwan,台湾
HK|22.32|114.17|hong kong,hong-kong,hongkong,香港
MO|22.20|113.54|macau,macao,澳門,澳门,マカオ
TH|15.87|100.99|thailand,thaïlande,タイ
TN|33.89|9.54|tunisia,tunisie,チュニジア
TR|38.96|35.24|turkey,türkiye,turquie,トルコ
UA|48.38|31.17|ukraine,ウクライナ
AE|23.42|53.85|united arab emirates,emirats arabes unis,émirats arabes unis,uae
GB|55.38|-3.44|united kingdom,royaume-uni,britain,イギリス,英国
US|37.09|-95.71|united states,états-unis,etats-unis,アメリカ,米国
VE|6.42|-66.59|venezuela,ベネズエラ
VN|14.06|108.28|vietnam,viêt nam,ベトナム
YE|15.55|48.52|yemen,yémen,イエメン
"""


# Arabic names, with the alternative spellings the press uses.
_ARABIC = """
AF|افغانستان
DZ|الجزائر
AR|الارجنتين
AU|استراليا
AT|النمسا
BH|البحرين
BD|بنغلادش,بنغلاديش
BE|بلجيكا
BJ|بنين
BR|البرازيل
BF|بوركينا فاسو,بوركينافاسو,بوركينا
CM|الكاميرون
CA|كندا
CF|افريقيا الوسطى
TD|تشاد
CN|الصين
CO|كولومبيا
CD|الكونغو الديمقراطية,جمهورية الكونغو الديمقراطية
CU|كوبا
DK|الدنمارك,الدانمارك
EG|مصر
ER|اريتريا
ET|اثيوبيا
FI|فنلندا
FR|فرنسا
DE|المانيا
GH|غانا
GR|اليونان
GN|غينيا كوناكري,غينيا
HT|هايتي
IN|الهند
ID|اندونيسيا
IR|ايران
IQ|العراق
IE|ايرلندا
IL|اسرائيل
IT|ايطاليا
CI|ساحل العاج,كوت ديفوار
JP|اليابان
JO|الاردن
KZ|كازاخستان
KE|كينيا
KW|الكويت
LB|لبنان
LY|ليبيا
ML|مالي
MR|موريتانيا
MX|المكسيك
MA|المغرب
MZ|موزمبيق
MM|ميانمار
NL|هولندا
NE|النيجر
NG|نيجيريا
KP|كوريا الشمالية
NO|النرويج
OM|سلطنة عمان
PK|باكستان
PS|فلسطين,قطاع غزة
PE|البيرو
PH|الفلبين
PL|بولندا
PT|البرتغال
QA|قطر
RO|رومانيا
RU|روسيا
RW|رواندا
SA|السعودية
SN|السنغال
SG|سنغافورة
SO|الصومال
ZA|جنوب افريقيا
KR|كوريا الجنوبية
SS|جنوب السودان
ES|اسبانيا
SD|السودان
SE|السويد
CH|سويسرا
SY|سوريا,سورية
TW|تايوان
TH|تايلاند,تايلند
TN|تونس
TR|تركيا
UA|اوكرانيا
AE|الامارات
GB|بريطانيا,المملكة المتحدة
US|الولايات المتحدة,امريكا,اميركا
VE|فنزويلا
VN|فيتنام
YE|اليمن
"""


def _fold(text: str) -> str:
    """Lowercase and strip accents (applied identically to aliases and text)."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return normalize_arabic("".join(c for c in decomposed if not unicodedata.combining(c)))


def _parse() -> tuple[dict[str, tuple[float, float]], dict[str, str]]:
    centroids: dict[str, tuple[float, float]] = {}
    aliases: dict[str, str] = {}
    generated = Path(__file__).with_name("countries.txt").read_text(encoding="utf-8")
    rest = [line for line in generated.splitlines() if line and not line.startswith("#")]
    for line in [*_TABLE.strip().splitlines(), *rest]:
        iso2, lat, lon, names = line.split("|")
        centroids[iso2] = (float(lat), float(lon))
        for name in names.split(","):
            if name:
                aliases[_fold(name.strip())] = iso2
    for line in _ARABIC.strip().splitlines():
        iso2, names = line.split("|")
        for name in names.split(","):
            aliases[_fold(name)] = iso2
    return centroids, aliases


def _cities() -> dict[str, str]:
    table: dict[str, str] = {}
    text = Path(__file__).with_name("cities.txt").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line and not line.startswith("#"):
            iso2, names = line.split("|")
            for name in names.split(","):
                table[_fold(name)] = iso2
    return table


CENTROIDS, ALIASES = _parse()
CITIES = {name: iso2 for name, iso2 in _cities().items() if name not in ALIASES}
_PLACES = {**CITIES, **ALIASES}
# "The Algerian press" names Algeria. "Malian" is left out: the same word means "financial".
_ADJECTIVES = {
    _fold(word): iso2
    for iso2, word in (
        pair.split("|")
        for pair in [
            "DZ|جزائري",
            "MA|مغربي",
            "TN|تونسي",
            "LY|ليبي",
            "MR|موريتاني",
            "EG|مصري",
            "SD|سوداني",
            "SY|سوري",
            "IQ|عراقي",
            "YE|يمني",
            "LB|لبناني",
            "PS|فلسطيني",
            "JO|أردني",
            "SA|سعودي",
            "AE|إماراتي",
            "TR|تركي",
            "IR|إيراني",
            "IL|إسرائيلي",
            "RU|روسي",
            "UA|أوكراني",
            "FR|فرنسي",
            "GB|بريطاني",
            "US|أمريكي",
            "US|أميركي",
            "CN|صيني",
            "TD|تشادي",
            "NG|نيجيري",
            "NE|نيجري",
            "SN|سنغالي",
            "BF|بوركيني",
        ]
    )
}
# "US strikes Iran": in capitals only, and not inside a title written all in capitals.
_HONG_KONG = re.compile(r"\bHong[ -]?Kong\w*", re.I)  # "Kong" is the Congo in Danish or Polish
_US = re.compile(r"\b(?:US|USA)\b")
# "Mali" is also "financial" or "my money": it only counts after a word that introduces a place.
_MALI = _fold("مالي")
_BEFORE_MALI = [
    _fold(w)
    for w in [
        "في",
        "من",
        "الى",
        "عن",
        "بين",
        "على",
        "ضد",
        "نحو",
        "شمال",
        "جنوب",
        "شرق",
        "غرب",
        "وسط",
        "دولة",
        "جمهورية",
        "حكومة",
        "رئيس",
        "جيش",
        "سفير",
        "وزراء",
        "وزير",
        "شعب",
        "عاصمة",
        "باماكو",
        "و",
        "داخل",
        "خارج",
        "اخبار",
        "الوضع",
        "حول",
        "ان",
    ]
]


@lru_cache(maxsize=1)
def _patterns() -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    """One pattern per script (Latin, CJK, Arabic); the longest name wins."""
    names = sorted(_PLACES, key=len, reverse=True)
    latin = "|".join(re.escape(n) for n in names if not _is_cjk(n) and not has_arabic(n))
    cjk = "|".join(re.escape(n) for n in names if _is_cjk(n))  # no word boundaries
    arabic = [n for n in names if has_arabic(n) and n != _MALI]
    defined = "|".join(re.escape(n[2:]) for n in arabic if n.startswith("ال"))
    plain = "|".join(re.escape(n) for n in arabic if not n.startswith("ال"))
    before = "|".join(rf"(?<=\b{w} )" for w in _BEFORE_MALI)
    adjectives = "|".join(sorted(_ADJECTIVES, key=len, reverse=True))
    return (
        re.compile(rf"(?<![\w-])(?:{latin})(?![\w-])"),
        re.compile(cjk),
        re.compile(
            rf"(?<![{LETTERS}])(?:"
            rf"[وف]?(?:[بك]?ال|لل)(?:{defined})|[وف]?[بكل]?(?:{plain})"
            rf"|(?:{before}|^){_MALI}|[وبفل]{_MALI}"
            rf"|(?<!اللغه )[وف]?(?:[بك]?ال|لل)?(?:{adjectives})(?:ه|ين|ون|ات|تين)?)(?![{LETTERS}])"
        ),
    )


def _is_cjk(text: str) -> bool:
    return any("぀" <= c <= "鿿" for c in text)


def _place(found: str) -> str:
    """Country of a match, once the particles attached to an Arabic name are removed."""
    if found in _PLACES:
        return _PLACES[found]
    bare = found.removeprefix("و").removeprefix("ف") if found[0] in "وف" else found
    for candidate in (bare, bare[1:], "ال" + bare[2:], found[1:]):
        if candidate in _PLACES:
            return _PLACES[candidate]
    for stem, iso2 in _ADJECTIVES.items():
        if stem in found:
            return iso2
    raise KeyError(found)


def detect_countries(text: str, limit: int = 5) -> list[str]:
    """Return ISO2 codes of countries mentioned in `text`, most frequent first."""
    counts: dict[str, int] = {}
    if not text.isupper() and (named := len(_US.findall(text))):
        counts["US"] = named
    folded = _fold(text)
    latin, cjk, arabic = _patterns()
    for pattern in (latin, cjk, arabic):
        if (pattern is cjk and not _is_cjk(folded)) or (
            pattern is arabic and not has_arabic(folded)
        ):
            continue
        for match in pattern.finditer(folded):
            iso2 = _place(match.group(0))
            counts[iso2] = counts.get(iso2, 0) + 1
    for iso2, n in countries_in(
        _HONG_KONG.sub(" ", text)
    ).items():  # the same mention may be read by both
        counts[iso2] = max(counts.get(iso2, 0), n)
    return sorted(counts, key=lambda k: -counts[k])[:limit]


@lru_cache(maxsize=1)
def _question_words() -> tuple[re.Pattern[str], dict[str, str], list[tuple[str, str]], set[str]]:
    """Nationalities and big cities. Read in questions only: in an article, « une entreprise
    française » does not say where the event took place."""
    exact: dict[str, str] = {}
    stems: list[tuple[str, str]] = []
    places: set[str] = set()
    for name in ("demonyms.txt", "cities_questions.txt"):
        for line in Path(__file__).with_name(name).read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            iso2, words = line.split("|")
            for word in filter(None, words.split(",")):
                if word.endswith("*") or "[" in word:
                    stems.append((word.removesuffix("*"), iso2))
                else:
                    exact[word] = iso2
                    if name.startswith("cities"):
                        places.add(word)
    names = "|".join(re.escape(w) for w in sorted(exact, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{names})(?![\w-])"), exact, stems, places


@lru_cache(maxsize=1)
def _stems() -> re.Pattern[str]:
    stems = sorted(_question_words()[2], key=lambda s: -len(s[0]))
    groups = "|".join(f"(?P<{iso2}_{i}>{stem})" for i, (stem, iso2) in enumerate(stems))
    endings = "(?:n?e?s?|ne|nes|er|en|em|es|a|as|o|os|h|he|hen)"
    return re.compile(rf"(?<![\w-])(?:{groups}){endings}(?![\w-])")


# « in French », « en russe », « auf Deutsch »: a language, not a country.
_LANGUAGE_BEFORE = re.compile(r"\b(?:en|in|auf|langue|language|idioma)\s+$")


def question_countries(text: str, limit: int = 5) -> list[str]:
    """Countries a question is about: names, nationalities and big cities, in order of
    frequency, then of appearance."""
    folded = _fold(text)
    exact, table, _, places = _question_words()
    taken: list[tuple[int, int, str]] = []
    for pattern in (exact, _stems()):
        for match in pattern.finditer(folded):
            if match.group(0) not in places and _LANGUAGE_BEFORE.search(folded[: match.start()]):
                continue
            if any(match.start() < end and start < match.end() for start, end, _ in taken):
                continue
            iso2 = table.get(match.group(0)) or (match.lastgroup or "").split("_")[0]
            taken.append((match.start(), match.end(), iso2))
    # « Hong Kong » must not be read again as « Kong ». Folding may change the length of a text
    # (never for Latin letters written in one character): it is then read whole.
    aligned = len(folded) == len(text)
    plain = detect_countries(_masked(text, taken) if aligned else text)
    counts = dict.fromkeys(plain, 1)
    for _, _, iso2 in sorted(taken):
        counts[iso2] = counts.get(iso2, 0) + 1
    return sorted(counts, key=lambda k: -counts[k])[:limit]


def without_countries(text: str) -> str:
    """The folded text without its countries and nationalities. Cities stay: « à Marioupol » asks
    about a place, not about the country."""
    folded = _fold(text)
    exact, _, _, places = _question_words()
    for pattern in (exact, _stems()):
        folded = pattern.sub(lambda m: m[0] if m[0] in places else " ", folded)
    for pattern in _patterns():
        folded = pattern.sub(lambda m: m[0] if m[0] in CITIES else " ", folded)
    for word in re.findall(r"[^\W\d_]+", folded):  # the declined forms of the other scripts
        if countries_in(word) and word not in CITIES and word not in places:
            folded = folded.replace(word, " ")
    return folded


def _masked(text: str, spans: list[tuple[int, int, str]]) -> str:
    for start, end, _ in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def country_from_name(name: str | None) -> str | None:
    if not name:
        return None
    folded = _fold(name.strip())
    if len(folded) == 2 and folded.upper() in CENTROIDS:
        return folded.upper()
    return ALIASES.get(folded)


def centroid(iso2: str) -> tuple[float, float] | None:
    return CENTROIDS.get(iso2.upper())


@lru_cache(maxsize=1)
def _french() -> dict[str, str]:
    text = Path(__file__).with_name("country_names_fr.txt").read_text(encoding="utf-8")
    rows = (line.split("|") for line in text.splitlines() if line and not line.startswith("#"))
    return {code: name for code, name in rows}


def country_fr(code: str) -> str:
    """French name of a country, or its code when unknown."""
    return _french().get(code.upper(), code.upper())

"""Countries named in Chinese, Korean, Russian, Ukrainian, Vietnamese, German, Spanish, Italian
and Polish. The accents and the capitals carry meaning there ("Mỹ" is a country, "my" is not),
so this reads the text as written, unlike `geo.detect_countries`.

A word that is more often something else than a country is left out: better to miss a country
than to invent one."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

LANGUAGES = (
    "zh-Hans",
    "zh-Hant-TW",
    "zh-Hant-HK",
    "ko",
    "ja",
    "ru",
    "uk",
    "vi",
    "de",
    "es",
    "it",
    "pl",
)
HAN_NAMES = ("zh-Hans", "zh-Hant-TW", "zh-Hant-HK", "ja")
LATIN_NAMES = ("de", "es", "it", "pl")
# Left out: "that" (Togo, ru), "means" (Sudan, ko), "shirt" and "idea" (Austria, Italy, vi),
# "brother" (UK, vi), first names (Denmark, pl), "handed over" (India, ko: see _KO_NEXT).
_AMBIGUOUS = {
    "того",
    "수단",
    "áo",
    "ý",
    "anh",
    "dania",
    "인도",
    "말리",
    "오만",
    "가나",
    "чад",
    "czad",
    "mali",
    "man",
    "nam",
}
_MORE = {
    "zh-Hans": "CN|北京,上海,中方,广东,新疆,西藏;HK|香港;MO|澳门,澳門;TW|台湾,台北,台海;US|华盛顿,白宫,美军,美方,特朗普政府;RU|莫斯科,俄军,俄方,克里姆林宫;"
    "UA|基辅,哈尔科夫,敖德萨,乌军,马里乌波尔;IL|以军,特拉维夫;PS|加沙,约旦河西岸;KR|首尔;KP|平壤,朝鲜;JP|东京;VN|河内,胡志明市;IR|德黑兰;SY|大马士革;LB|贝鲁特;"
    "FR|巴黎;DE|柏林;GB|伦敦;PL|华沙;IN|新德里;SD|喀土穆;EG|开罗;TR|安卡拉,伊斯坦布尔;ML|巴马科;NE|尼亚美;CD|金沙萨;SA|沙特;YE|也门",
    "zh-Hant-TW": "TW|臺灣,台灣,臺北,台北,高雄,金門,台海,行政院,立法院;US|華盛頓,白宮,美軍;RU|俄軍,克里姆林宮;UA|基輔,烏軍,烏克蘭,馬里烏波爾;IL|以軍,特拉維夫;PS|加薩,加沙;"
    "KR|首爾,南韓;KP|平壤,北韓;JP|東京;VN|河內;IR|德黑蘭;CN|中共,廣東;HK|香港;LB|貝魯特;YE|葉門;SA|沙烏地;SD|蘇丹;TD|查德",
    "ko": "KR|서울,한국,부산;KP|평양,북한,김정은;US|워싱턴,백악관,미군;CN|베이징,중국군;JP|도쿄;RU|모스크바,러시아군,크렘린;UA|키이우,우크라;TW|타이베이;PS|가자지구;IL|텔아비브;"
    "IR|테헤란;VN|하노이;ML|말리 정부,말리 군;IN|뉴델리",
    "ru": "RU|Москва,Москве,Москвы,Москву,Кремль,Кремля,РФ;UA|Киев,Киеве,Киева,Харьков,Одесса,Одессе,Одессу,ВСУ,Донбасс;US|США,Вашингтон,Белый дом;CN|Пекин,КНР;KP|КНДР,Пхеньян;"
    "KR|Сеул;IL|Тель-Авив,ЦАХАЛ;PS|Газа,Газе,Газы,Газу;IR|Тегеран;BY|Минск,Минске;GB|Лондон;FR|Париж,Париже;DE|Берлин,ФРГ;TR|Анкара,Стамбул;CD|ДР Конго;AE|ОАЭ;TW|Тайбэй;ML|Мали,Бамако",
    "uk": "UA|Київ,Києві,Києва,Харків,Харкові,Харкова,Одеса,Одесі,Одеси,Донбас,ЗСУ,Львів,Львові;RU|Москва,Москві,Кремль,РФ,росіяни,Росіяни;US|США,Вашингтон,Білий дім;"
    "CN|Пекін,КНР;KP|КНДР,Пхеньян;KR|Сеул;IL|Тель-Авів;PS|Газа,Газі,Гази;IR|Тегеран;BY|Мінськ;GB|Лондон;FR|Париж;DE|Берлін;PL|Варшава,Варшаві;TR|Анкара;AE|ОАЕ",
    "vi": "VN|Hà Nội,TP.HCM,TP HCM,Đà Nẵng,Thủ tướng Phạm;CN|Bắc Kinh;US|Washington,Nhà Trắng;RU|Moscow,Điện Kremlin;UA|Kiev,Kyiv;KP|Bình Nhưỡng;KR|Seoul;TW|Đài Bắc;"
    "PS|Gaza,Dải Gaza;IR|Tehran;GB|nước Anh,Vương quốc Anh,Anh Quốc;IT|nước Ý,Italy,Italia;AT|nước Áo;JP|Tokyo,Nhật",
    "de": "GB|Großbritannien,Vereinigtes Königreich;US|USA,Washington;RU|Moskau,Kreml;UA|Kiew;CN|Peking;DE|Berlin,Bundesregierung;ML|Bamako;PS|Gazastreifen;IT|Rom;PL|Warschau",
    "es": "US|EE.UU.,EE UU,EEUU,Washington;RU|Moscú,Kremlin;UA|Kiev,Kyiv;CN|Pekín;ES|Madrid;PS|Franja de Gaza;GB|Londres;KP|Pyongyang;IR|Teherán",
    "it": "US|Usa,Stati Uniti,Washington;RU|Mosca,Cremlino;UA|Kiev;CN|Pechino;IT|Roma;PS|Striscia di Gaza;GB|Gran Bretagna,Londra;IR|Teheran",
    "pl": "US|USA,Waszyngton,Biały Dom;RU|Moskwa,Moskwie,Moskwy,Kreml;UA|Kijów,Kijowie,Kijowa;CN|Pekin,Chin,Chinami,Chinom;PL|Warszawa,Warszawie,Warszawy,RP;DE|Niemiec,Berlin;"
    "BY|Mińsk;GB|Wielkiej Brytanii,Londyn;PS|Strefa Gazy,Strefie Gazy;KP|Korei Północnej,Pjongjang;KR|Korei Południowej",
}  # fmt: skip
# Read before the names they contain, and worth no country.
_DECOYS = ("印度洋", "印度教", "马里兰", "馬里蘭", "北大西洋", "几内亚湾", "幾內亞灣")
# Adjectives: "российские войска", "chińska armia". Lowercase, any ending.
_ADJECTIVES = {
    "RU": "российск,російськ,rosyjsk", "UA": "украинск,українськ,ukraińsk", "US": "американск,американськ,amerykańsk",
    "CN": "китайск,китайськ,chińsk", "IL": "израильск,ізраїльськ,izraelsk", "IR": "иранск,іранськ,irańsk",
    "PL": "польск,польськ,polsk", "DE": "немецк,німецьк,niemieck", "FR": "французск,французьк,francusk",
    "GB": "британск,британськ,brytyjsk", "BY": "белорусск,білоруськ,białorusk", "TR": "турецк,турецьк,tureck",
    "KP": "северокорейск,північнокорейськ,północnokoreańsk", "KR": "южнокорейск,південнокорейськ,południowokoreańsk",
    "SY": "сирийск,сирійськ,syryjsk", "JP": "японск,японськ,japońsk",
}  # fmt: skip
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_HAN = re.compile(r"[\u3400-\u9fff]")
_HANGUL = re.compile(r"[\uac00-\ud7a3]")
_VIETNAMESE = re.compile(r"[ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)
_CAPITAL = "".join(
    c
    for c in map(chr, range(0x41, 0x1EFA))
    if c.isupper() and unicodedata.name(c, "").startswith("LATIN")
)


def _table() -> dict[str, dict[str, str]]:
    names: dict[str, dict[str, str]] = {code: {} for code in LANGUAGES}
    lines = Path(__file__).with_name("country_names.txt").read_text(encoding="utf-8").splitlines()
    for line in lines:
        if line.startswith("#") or not line:
            continue
        iso2, *columns = line.split("|")
        for code, column in zip(LANGUAGES, columns, strict=True):
            for name in column.split(","):
                name = unicodedata.normalize("NFC", re.sub(r"\s*[(（].*", "", name)).strip()
                if len(name) >= 2 and name.casefold() not in _AMBIGUOUS:
                    names[code].setdefault(name, iso2)
    for code, text in _MORE.items():
        for group in text.split(";"):
            iso2, listed = group.split("|")
            for name in listed.split(","):
                names[code][name] = iso2
    return names


def _any(names: dict[str, str]) -> str:
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))


def _slavic(names: dict[str, str]) -> dict[str, str]:
    """Stems: the last vowel of a one-word name changes with its case ("Россия", "России")."""
    out = {}
    for name, iso2 in names.items():
        stem = re.sub(r"[аеиіїйоуыьэюяaeiouy]$", "", name) if " " not in name else name
        out[stem if len(stem) >= 4 else name] = iso2
    return out


@lru_cache(maxsize=1)
def _patterns() -> dict[str, tuple[re.Pattern[str], dict[str, str]]]:
    table = _table()
    han = {n: c for code in HAN_NAMES for n, c in table[code].items() if _HAN.search(n)}
    han |= dict.fromkeys(_DECOYS, "")
    cyrillic = _slavic({**table["uk"], **table["ru"]})
    polish = _slavic(table["pl"])
    latin = {n: c for code in ("de", "es", "it") for n, c in table[code].items()}
    adjectives = {s: iso2 for iso2, stems in _ADJECTIVES.items() for s in stems.split(",")}
    return {
        "han": (re.compile(f"({_any(han)})"), han),
        "ko": (re.compile(rf"(?<![\uac00-\ud7a3])({_any(table['ko'])})"), table["ko"]),
        "cyrillic": (re.compile(rf"(?<!\w)({_any(cyrillic)})(?=\w{{0,3}}(?!\w))"), cyrillic),
        "adjectives": (re.compile(rf"(?<!\w)({_any(adjectives)})(?=\w{{0,4}}(?!\w))", re.I), adjectives),
        # "Mỹ Linh" and "Thúy Nga" are people: a one-word name must stand alone.
        "vi": (
            re.compile(
                rf"(?<![\w-])(?<![{_CAPITAL}]\w )(?<![{_CAPITAL}]\w\w )(?<![{_CAPITAL}]\w\w\w )"
                rf"({_any(table['vi'])})(?![\w-])(?! [{_CAPITAL}]\w*\b(?! [{_CAPITAL}]))(?! luật)"
            ),
            table["vi"],
        ),
        "latin": (re.compile(rf"(?<![\w-])({_any(latin)})(?=s?(?![\w-]))"), latin),
        "pl": (re.compile(rf"(?<![\w-])({_any(polish)})(?=(?:a|y|i|ie|ii|ę|ą|e|u|em|om|ami|ach|ów|o)?(?![\w-]))"), polish),
    }  # fmt: skip


def countries_in(text: str) -> Counter[str]:
    text = unicodedata.normalize("NFC", text)
    if _CYRILLIC.search(text):
        scripts = ["cyrillic", "adjectives"]
    elif _HANGUL.search(text):
        scripts = ["ko"]
    elif _HAN.search(text):
        scripts = ["han"]
    elif _VIETNAMESE.search(text):
        scripts = ["vi"]
    else:
        scripts = ["latin", "pl", "adjectives"]
    counts: Counter[str] = Counter()
    seen: set[int] = set()  # "Iran" is written the same in Spanish and in Polish
    for script in scripts:
        pattern, names = _patterns()[script]
        for match in pattern.finditer(text):
            key = match.group(1)
            iso2 = names.get(key) or names.get(key.lower())
            if iso2 and match.start() not in seen:
                seen.add(match.start())
                counts[iso2] += 1
    return counts

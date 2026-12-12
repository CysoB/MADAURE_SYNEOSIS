"""Country-level gazetteer (v0.1 geocoding seed, derived from APP_NEWS map_geography.py).

Maps multilingual country names (EN/FR/JA) to ISO 3166-1 alpha-2 codes and centroids.
City-level geocoding (GeoNames) arrives in R4.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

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


def _fold(text: str) -> str:
    """Lowercase and strip accents (applied identically to aliases and text)."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _parse() -> tuple[dict[str, tuple[float, float]], dict[str, str]]:
    centroids: dict[str, tuple[float, float]] = {}
    aliases: dict[str, str] = {}
    for line in _TABLE.strip().splitlines():
        iso2, lat, lon, names = line.split("|")
        centroids[iso2] = (float(lat), float(lon))
        for name in names.split(","):
            aliases[_fold(name.strip())] = iso2
    return centroids, aliases


CENTROIDS, ALIASES = _parse()


@lru_cache(maxsize=1)
def _pattern() -> re.Pattern[str]:
    latin = sorted((a for a in ALIASES if not _is_cjk(a)), key=len, reverse=True)
    cjk = sorted((a for a in ALIASES if _is_cjk(a)), key=len, reverse=True)
    parts = [rf"(?<![\w-]){re.escape(a)}(?![\w-])" for a in latin]
    parts += [re.escape(a) for a in cjk]  # no word boundaries in Japanese
    return re.compile("|".join(parts))


def _is_cjk(text: str) -> bool:
    return any("぀" <= c <= "鿿" for c in text)


def detect_countries(text: str, limit: int = 5) -> list[str]:
    """Return ISO2 codes of countries mentioned in `text`, most frequent first."""
    counts: dict[str, int] = {}
    for match in _pattern().finditer(_fold(text)):
        iso2 = ALIASES[match.group(0)]
        counts[iso2] = counts.get(iso2, 0) + 1
    return sorted(counts, key=lambda k: -counts[k])[:limit]


def country_from_name(name: str | None) -> str | None:
    if not name:
        return None
    folded = _fold(name.strip())
    if len(folded) == 2 and folded.upper() in CENTROIDS:
        return folded.upper()
    return ALIASES.get(folded)


def centroid(iso2: str) -> tuple[float, float] | None:
    return CENTROIDS.get(iso2.upper())

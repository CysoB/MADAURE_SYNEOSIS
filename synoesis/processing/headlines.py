"""Headlines made readable for the translation models.

The models learnt whole sentences: quotation marks they never met become invented syllables,
an acronym becomes another one, and the Chinese characters Korean headlines use as
abbreviations are read as names. Only the text given to the model changes; the original stays
the reference and the checks are made against it."""

from __future__ import annotations

import re

_QUOTES = str.maketrans(
    {
        "«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‟": '"', "‹": '"', "›": '"',
        "‘": "'", "’": "'", "‚": "'", "`": "'", "ʼ": "'", "＇": "'", "＂": '"',
        "…": "...", "–": "-", "—": " - ", "―": " - ", "‑": "-", "\u00a0": " ", "\u202f": " ",
        "\u200b": "", "\u2060": "", "ㆍ": "·",
    }
)  # fmt: skip
# Chinese and Japanese quotes are in the vocabulary of their models: left as they are.
_KO_HANJA = {
    "北": "북한 ", "南": "남한 ", "美": "미국 ", "中": "중국 ", "日": "일본 ", "韓": "한국 ",
    "英": "영국 ", "佛": "프랑스 ", "獨": "독일 ", "러": "러시아 ", "伊": "이탈리아 ",
    "軍": "군 ", "與": "여당 ", "野": "야당 ", "檢": "검찰 ", "靑": "청와대 ", "黨": "당 ",
    "李": "이", "曺": "조", "尹": "윤", "金": "김", "朴": "박", "崔": "최", "鄭": "정",
    "文": "문", "安": "안", "韓美": "한미 ", "南北": "남북 ", "前": "전 ", "故": "고 ",
    "女": "여성 ", "男": "남성 ", "檢察": "검찰 ", "對": "대", "反": "반", "親": "친", "新": "신",
}  # fmt: skip
_HANJA = re.compile("|".join(sorted((k for k in _KO_HANJA if k != "러"), key=len, reverse=True)))
_ACRONYMS = {
    "uk": {
        "МЗС": "Міністерство закордонних справ", "РФ": "Росія", "ЗСУ": "українська армія",
        "ВПС": "військово-повітряні сили", "ППО": "протиповітряна оборона", "НБУ": "Національний банк України",
        "САП": "антикорупційна прокуратура", "НАБУ": "антикорупційне бюро", "ДСНС": "служба порятунку",
        "СБУ": "служба безпеки України", "ОВА": "обласна адміністрація", "ГУР": "військова розвідка",
        "ОП": "Офіс президента", "БПЛА": "дрон", "ЗМІ": "засоби масової інформації", "ЄС": "Європейський Союз",
        "ОАЕ": "Об'єднані Арабські Емірати", "КНДР": "Північна Корея", "ВР": "парламент",
    },
    "ru": {
        "МИД": "министерство иностранных дел", "РФ": "Россия", "ВСУ": "украинская армия",
        "ПВО": "противовоздушная оборона", "ВВС": "военно-воздушные силы", "ЦБ": "центральный банк",
        "СК": "Следственный комитет", "БПЛА": "дрон", "СМИ": "средства массовой информации",
        "ЕС": "Европейский союз", "КНДР": "Северная Корея", "ОАЭ": "Объединенные Арабские Эмираты",
        "МЧС": "служба спасения", "ГД": "Государственная дума", "ФСБ": "федеральная служба безопасности",
        "МВД": "министерство внутренних дел", "ВС": "вооруженные силы",
    },
}  # fmt: skip
_CAPITALS = re.compile(r"(?<!\w)[А-ЯІЇЄҐ]{2,5}(?!\w)")
# Marks a newsroom adds around a Korean headline: [속보] flash, (종합) summary, [포토] photo.
_KO_MARKS = re.compile(
    r"^\s*\[[^\]]{1,12}\]\s*|\s*\((?:종합\d?|상보|속보|영상|포토)\)|\s*\[[^\]]{1,8}\]\s*$"
)


def prepare(text: str, language: str) -> str:
    """Text to give to the model for a language. Never stored nor shown."""
    if language in ("zh", "zh-hant", "ja"):
        return text
    text = text.translate(_QUOTES)
    if language == "ko":
        text = _HANJA.sub(lambda m: _KO_HANJA[m.group(0)], _KO_MARKS.sub("", text) or text)
        text = text.replace("...", ", ")
    elif table := _ACRONYMS.get(language):
        text = _CAPITALS.sub(lambda m: table.get(m.group(0), m.group(0)), text)
    return re.sub(r"[ \t]+(?=[,;])|(?<=[ \t])[ \t]+", "", text).strip()

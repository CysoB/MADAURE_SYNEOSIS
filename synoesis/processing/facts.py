"""Hard facts of a text that code can compare across languages: numbers and dates."""

from __future__ import annotations

import re

_EASTERN = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹０１２３４５６７８９٫٬", "012345678901234567890123456789.,"
)
_NUMBER = re.compile(r"\d+(?:[.,\u00a0\u202f ]\d{3})+(?![\d])|\d+(?:[.,]\d+)?")
_HAN_DIGIT = {c: n for n, c in enumerate("〇一二三四五六七八九")} | {"零": 0, "两": 2, "兩": 2}
_HAN_UNIT = {"十": 10, "百": 100, "千": 1000}
_HAN_BIG = {"万": 10**4, "萬": 10**4, "만": 10**4, "亿": 10**8, "億": 10**8, "억": 10**8}
_HAN = re.compile(r"[〇零一二两兩三四五六七八九十百千]{2,}")
_SCALED = re.compile(r"(\d+(?:[.,]\d+)?)\s*([万萬만亿億억])(?:(\d{1,4})(?!\d))?")
_WORD_SCALE = re.compile(
    r"(\d+(?:[.,]\d+)?)[\s\u00a0\u202f]*"
    r"(thousand|mille|тыс\w*|nghìn|ngàn|ألف|آلاف|천|"
    r"million|millions|млн|миллион\w*|triệu|مليون|ملايين|"
    r"billion|billions|milliard|milliards|млрд|миллиард\w*|tỷ|tỉ|مليار)\b",
    re.I,
)


def _scale(word: str) -> int:
    word = word.lower()
    if word.startswith(("thousand", "mille", "тыс", "ngh", "ngà", "ألف", "آلاف", "천")):
        return 10**3
    if word.startswith(("million", "млн", "миллион", "triệu", "مليون", "ملايين")):
        return 10**6
    return 10**9


def _value(raw: str) -> float:
    raw = raw.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if re.fullmatch(r"\d+(?:[.,]\d{3})+", raw):
        return float(re.sub(r"[.,]", "", raw))
    return float(raw.replace(",", "."))


def _han(text: str) -> int | None:
    if not any(c in _HAN_UNIT for c in text):
        # A year or a code written digit by digit.
        return int("".join(str(_HAN_DIGIT[c]) for c in text)) if len(text) >= 3 else None
    total = current = 0
    for c in text:
        if c in _HAN_UNIT:
            total += (current or 1) * _HAN_UNIT[c]
            current = 0
        else:
            current = _HAN_DIGIT[c]
    return total + current


def numbers(text: str) -> set[float]:
    """Numbers of a text whatever its digits: 12 000, 12,000, 1.2万, ١٢٠٠٠ and 12 mille are one."""
    text = text.translate(_EASTERN)
    found: set[float] = set()

    def scaled(m: re.Match[str]) -> str:
        found.add(_value(m[1]) * _HAN_BIG[m[2]] + float(m[3] or 0))
        return " "

    def worded(m: re.Match[str]) -> str:
        found.add(round(_value(m[1]) * _scale(m[2]), 3))
        return " "

    text = _WORD_SCALE.sub(worded, _SCALED.sub(scaled, text))
    found |= {_value(m[0]) for m in _NUMBER.finditer(text)}
    found |= {float(v) for m in _HAN.finditer(text) if (v := _han(m[0])) is not None}
    return found

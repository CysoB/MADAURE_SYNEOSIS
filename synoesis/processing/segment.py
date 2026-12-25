"""Words of the languages written without spaces, or whose endings hide the word.

Used by the lexical index (BM25 splits on spaces) and by the entity model, which sees a whole
Chinese or Japanese sentence as one word otherwise. Each segmenter loads on first use.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from functools import lru_cache
from typing import Any

log = logging.getLogger(__name__)
_lock = threading.Lock()
KANA = re.compile(r"[\u3040-\u30ff]")
HAN = re.compile(r"[\u3400-\u9fff]")
HANGUL = re.compile(r"[\uac00-\ud7af]")
CYRILLIC = re.compile(r"[\u0400-\u04ff]")
# Characters that exist in only one of the two Chinese scripts, among the most frequent.
_TRADITIONAL = set(
    "國會長時說對們從來後與這東車電話開關發學實際產業務經濟團體總統選舉軍戰機場華臺灣區議員門圖為藝創應閉聯條約歲難題顯點調驗種類讓護認還過進運邊動員報導權黨"
)
_SIMPLIFIED = set(
    "国会长时说对们从来后与这东车电话开关发学实际产业务经济团体总统选举军战机场华台湾区议员门图为艺创应闭联条约岁难题显点调验种类让护认还过进运边动员报导权党"
)
_ONLY_T, _ONLY_S = _TRADITIONAL - _SIMPLIFIED, _SIMPLIFIED - _TRADITIONAL


def script_language(text: str) -> str | None:
    """Language given away by its script: ja, ko, zh, zh-hant. None for the other scripts."""
    kana, han, hangul = (len(p.findall(text)) for p in (KANA, HAN, HANGUL))
    if hangul > max(kana, han):
        return "ko"
    # A Chinese text quoting one Japanese word stays Chinese; a headline has few kana.
    if kana and (kana * 8 >= han or (kana >= 2 and len(text) < 120)):
        return "ja"
    if han >= 4 and han * 3 >= len(re.findall(r"[A-Za-z]", text)):
        traditional = sum(c in _ONLY_T for c in text)
        simplified = sum(c in _ONLY_S for c in text)
        return "zh-hant" if traditional > simplified else "zh"
    return None


@lru_cache(maxsize=1)
def _jieba() -> Any:
    import jieba

    jieba.setLogLevel(logging.ERROR)
    return jieba


@lru_cache(maxsize=1)
def _tagger() -> Any:
    from fugashi import Tagger

    return Tagger()


@lru_cache(maxsize=1)
def _kiwi() -> Any:
    from kiwipiepy import Kiwi

    return Kiwi(num_workers=1, load_multi_dict=False)  # 320 MB instead of 540


@lru_cache(maxsize=4)
def _stemmer(name: str) -> Any:
    import snowballstemmer

    return snowballstemmer.stemmer(name)


def _japanese(text: str) -> list[str]:
    return [w.surface for w in _tagger()(text)]


def _korean(text: str) -> list[str]:
    # Particles (J*) and endings (E*) are cut from the word and dropped by the index.
    return [text[t.start : t.start + t.len] for t in _kiwi().tokenize(text) if t.len]


def words(text: str, language: str) -> list[str]:
    """Surface words, in order; the text itself split on spaces for the other languages."""
    cut: dict[str, Callable[[str], Any]] = {
        "zh": lambda t: _jieba().cut(t), "zh-hant": lambda t: _jieba().cut(t),
        "ja": _japanese, "ko": _korean,
    }  # fmt: skip
    if language not in cut:
        return text.split()
    with _lock:  # none of these libraries promises thread safety
        return [w for w in cut[language](text) if w.strip()]


def spaced(text: str, language: str | None = None) -> tuple[str, list[int]]:
    """The text with a space between words, and for each of its characters the offset it had
    in the original: what a model finds in it can be cited from the original."""
    language = language or script_language(text) or ""
    if language not in ("zh", "zh-hant", "ja", "ko"):
        return text, list(range(len(text)))
    out: list[str] = []
    offsets: list[int] = []
    position = 0
    for word in words(text, language):
        start = text.find(word, position)
        if start < 0:
            continue
        gap = text[position:start]
        if out:
            out.append(gap or " ")
            offsets.extend(range(position, start) if gap else [start])
        else:
            out.append(gap)
            offsets.extend(range(position, start))
        out.append(word)
        offsets.extend(range(start, start + len(word)))
        position = start + len(word)
    tail = text[position:]
    return "".join(out) + tail, offsets + list(range(position, len(text)))


def index_terms(text: str, language: str | None = None) -> str:
    """Extra terms for the lexical index, beside the text itself. The same function reads the
    question, so both sides are cut in the same way."""
    from synoesis.processing.arabic import has_arabic, search_text

    found = script_language(text)
    if found:
        return " ".join(w for w in words(text, found) if re.search(r"\w", w))
    if has_arabic(text):
        return search_text(text)  # a light stemmer was measured: no gain (D68)
    if CYRILLIC.search(text):
        with _lock:
            return " ".join(_stemmer("russian").stemWords(re.findall(r"\w+", text.lower())))
    return ""

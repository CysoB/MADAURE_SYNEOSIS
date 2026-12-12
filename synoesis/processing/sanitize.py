"""Sanitization of collected content before any further use.

Removes hidden HTML, zero-width and bidi control characters, Unicode "tag" characters
(U+E0000-U+E007F, used to smuggle invisible instructions), control characters and long
encoded blobs. Hidden payloads are returned separately so the injection scanner sees them.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Tag

from synoesis.processing.normalize import collapse_whitespace

_ZERO_WIDTH = re.compile("[​-‏⁠-⁤﻿᠎­͏ᅟᅠㅤ]")
_BIDI = re.compile("[‪-‮⁦-⁩]")
_TAGS = re.compile("[\U000e0000-\U000e007f]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_BASE64_BLOB = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{120,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_BLOB = re.compile(r"\b[0-9a-fA-F]{96,}\b")
_DATA_URI = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+", re.I)
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d]*[1-9])|"
    r"opacity\s*:\s*0(?![.\d]*[1-9])|(?<!-)color\s*:\s*(#fff(fff)?|white|transparent)\b",
    re.I,
)


@dataclass
class SanitizeResult:
    text: str
    hidden_payloads: list[str] = field(default_factory=list)
    removed: dict[str, int] = field(default_factory=dict)

    @property
    def suspicious(self) -> bool:
        return bool(self.removed.get("unicode_tags") or self.removed.get("hidden_html"))


def _decode_tags(text: str) -> str:
    """Unicode tag characters mirror ASCII: recover the smuggled message."""
    return "".join(
        chr(ord(c) - 0xE0000) for c in _TAGS.findall(text) if 0x20 <= ord(c) - 0xE0000 < 0x7F
    )


def strip_hidden_html(markup: str) -> tuple[str, list[str]]:
    """Return (visible text, hidden texts) from HTML."""
    soup = BeautifulSoup(markup, "lxml")
    for tag in soup(["script", "style", "noscript", "template", "head"]):
        tag.decompose()
    hidden: list[str] = []
    for node in soup.find_all(True):
        if not isinstance(node, Tag) or node.decomposed:
            continue
        style = str(node.get("style", ""))
        if (
            node.has_attr("hidden")
            or node.get("aria-hidden") == "true"
            or _HIDDEN_STYLE.search(style)
        ):
            hidden_text = node.get_text(" ", strip=True)
            if hidden_text:
                hidden.append(hidden_text)
            node.decompose()
    return soup.get_text("\n"), hidden


def sanitize(content: str | None, is_html: bool | None = None) -> SanitizeResult:
    if not content:
        return SanitizeResult(text="")
    removed: dict[str, int] = {}
    hidden: list[str] = []
    text = content
    if is_html is None:
        is_html = bool(re.search(r"<[a-zA-Z][^>]*>", text))
    if is_html:
        text, hidden_html = strip_hidden_html(text)
        if hidden_html:
            removed["hidden_html"] = len(hidden_html)
            hidden.extend(hidden_html)

    if tags := _TAGS.findall(text):
        removed["unicode_tags"] = len(tags)
        if decoded := _decode_tags(text):
            hidden.append(decoded)
        text = _TAGS.sub("", text)
    for name, pattern in (("zero_width", _ZERO_WIDTH), ("bidi", _BIDI), ("control", _CONTROL)):
        text, count = pattern.subn("", text)
        if count:
            removed[name] = count

    text = unicodedata.normalize("NFKC", text)
    for name, pattern in (
        ("data_uri", _DATA_URI),
        ("base64_blob", _BASE64_BLOB),
        ("hex_blob", _HEX_BLOB),
    ):
        text, count = pattern.subn(" ", text)
        if count:
            removed[name] = count
    return SanitizeResult(text=collapse_whitespace(text), hidden_payloads=hidden, removed=removed)

"""Article metadata extraction: JSON-LD (NewsArticle), Open Graph, then trafilatura.

Full text is extracted only when the source policy allows it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import extruct
import trafilatura
from lxml import html as lxml_html

from synoesis.processing.normalize import collapse_whitespace, parse_datetime

_ARTICLE_TYPES = {
    "NewsArticle",
    "Article",
    "ReportageNewsArticle",
    "AnalysisNewsArticle",
    "BlogPosting",
    "OpinionNewsArticle",
}


@dataclass
class ArticleMetadata:
    title: str | None = None
    description: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    modified_at: datetime | None = None
    language: str | None = None
    site_name: str | None = None
    canonical_url: str | None = None
    text: str | None = None
    sources: list[str] = field(default_factory=list)


def _types(node: dict[str, Any]) -> set[str]:
    value = node.get("@type", [])
    return set(value if isinstance(value, list) else [value])


def _find_article(jsonld: list[dict[str, Any]]) -> dict[str, Any] | None:
    stack = list(jsonld)
    while stack:
        node = stack.pop(0)
        if not isinstance(node, dict):
            continue
        if _types(node) & _ARTICLE_TYPES:
            return node
        stack.extend(node.get("@graph", []))
    return None


def _author_name(value: Any) -> str | None:
    if isinstance(value, list):
        names = [_author_name(v) for v in value]
        return ", ".join(n for n in names if n) or None
    if isinstance(value, dict):
        return value.get("name")
    return value if isinstance(value, str) else None


def extract_article(markup: str, url: str, want_text: bool) -> ArticleMetadata:
    meta = ArticleMetadata()
    try:
        data = extruct.extract(
            markup, base_url=url, syntaxes=["json-ld", "opengraph"], uniform=True
        )
    except Exception:
        data = {}
    article = _find_article(data.get("json-ld", []))
    if article:
        meta.sources.append("json-ld")
        meta.title = article.get("headline")
        meta.description = article.get("description")
        meta.author = _author_name(article.get("author"))
        meta.published_at = parse_datetime(article.get("datePublished"))
        meta.modified_at = parse_datetime(article.get("dateModified"))
        meta.language = (
            article.get("inLanguage") if isinstance(article.get("inLanguage"), str) else None
        )
    og = (data.get("opengraph") or [{}])[0]
    if og:
        meta.sources.append("opengraph")
        meta.title = meta.title or og.get("og:title")
        meta.description = meta.description or og.get("og:description")
        meta.site_name = og.get("og:site_name")
        meta.published_at = meta.published_at or parse_datetime(og.get("article:published_time"))

    try:
        tree = lxml_html.fromstring(markup)
        canonical = tree.xpath("//link[@rel='canonical']/@href")
        meta.canonical_url = str(canonical[0]) if canonical else None
        if not meta.title:
            title = tree.xpath("//title/text()")
            meta.title = collapse_whitespace(str(title[0])) if title else None
        meta.language = meta.language or (tree.get("lang") or None)
    except (ValueError, lxml_html.etree.ParserError):
        pass

    if want_text:
        meta.text = trafilatura.extract(
            markup, url=url, include_comments=False, favor_precision=True
        )
        if not meta.published_at:
            tmeta = trafilatura.extract_metadata(markup)
            meta.published_at = parse_datetime(tmeta.date) if tmeta and tmeta.date else None
    return meta

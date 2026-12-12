"""Normalization helpers: UTC dates, canonical URLs, HTML to text."""

from __future__ import annotations

import html
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

_TRACKING_PARAMS = re.compile(
    r"^(utm_\w+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|ref|ref_src|cmpid|xtor|at_\w+|ocid)$",
    re.I,
)
_COMPACT_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})T?(\d{2})(\d{2})(\d{2})Z?$")


def to_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_datetime(value: str | int | float | time.struct_time | None) -> datetime | None:
    """Parse ISO 8601, RFC 2822, GDELT compact dates, epoch milliseconds or struct_time."""
    if value is None or value == "":
        return None
    if isinstance(value, time.struct_time):
        return datetime(*value[:6], tzinfo=UTC)
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(seconds, tz=UTC)
    text = value.strip()
    if match := _COMPACT_DATE.match(text):
        year, month, day, hour, minute, second = map(int, match.groups())
        return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    try:
        return to_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        pass
    try:
        return to_utc(parsedate_to_datetime(text))
    except (TypeError, ValueError):
        return None


def canonical_url(url: str) -> str:
    """Lowercase scheme/host, drop default ports, fragments and tracking parameters."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        return url.strip()
    host = (parts.hostname or "").lower()
    if parts.port and not (
        (parts.scheme == "http" and parts.port == 80)
        or (parts.scheme == "https" and parts.port == 443)
    ):
        host = f"{host}:{parts.port}"
    query = urlencode(
        sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not _TRACKING_PARAMS.match(k)
        )
    )
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunsplit((parts.scheme.lower(), host, path, query, ""))


ENTITY = re.compile(r"&(#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")


def html_to_text(markup: str | None) -> str:
    """Convert HTML (or plain text containing entities) to whitespace-normalized text."""
    if not markup:
        return ""
    if "<" in markup and ">" in markup:
        soup = BeautifulSoup(markup, "lxml")
        for tag in soup(["script", "style", "noscript", "template", "head"]):
            tag.decompose()
        text = soup.get_text("\n")
    else:
        text = html.unescape(markup)
    if ENTITY.search(text):  # feeds that escape twice (&amp;#039;) leave entities behind
        text = html.unescape(text)
    return collapse_whitespace(text)


def collapse_whitespace(text: str) -> str:
    text = re.sub(r"[ \t\f\v ]+", " ", text)
    text = re.sub(r" *\n[\n ]*", "\n", text)
    return text.strip()

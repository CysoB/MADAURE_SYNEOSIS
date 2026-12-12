"""Newsletter parsing: MIME, HTML to text, digest segmentation, tracking-link filtering.

Links are never followed here. Only "clear" final URLs (no tracker host, no redirect
pattern) are kept; everything else is dropped."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import parse_qsl, urlsplit

from bs4 import BeautifulSoup, Tag

from synoesis.processing.normalize import collapse_whitespace, html_to_text, parse_datetime

_TRACKER_HOSTS = re.compile(
    r"(^|\.)(list-manage\.com|mailchi\.mp|sendgrid\.net|mandrillapp\.com|mailgun\.org|"
    r"mjt\.lu|sendibt\d*\.com|sendinblue\.com|hubspotlinks\.com|exacttarget\.com|"
    r"substackcdn\.com|beehiiv\.com|cmail\d+\.com|createsend\d*\.com|rs6\.net|"
    r"links\.[\w.-]+|click\.[\w.-]+|email\.[\w.-]+|trk\.[\w.-]+|track\.[\w.-]+|t\.co)$",
    re.I,
)
_TRACKER_PATHS = re.compile(r"/(click|track|redirect|ls/click|r|c|e|wf/click)(/|$)", re.I)
_REDIRECT_PARAMS = {"url", "u", "redirect", "redirect_url", "target", "dest", "destination"}
_FOOTER = re.compile(
    r"unsubscribe|se désabonner|désinscri|désabonn|manage (your )?preferences|"
    r"view (it )?in (your )?browser|配信停止|購読解除",
    re.I,
)
_CONFIRMATION = re.compile(
    r"confirm (your )?(subscription|email)|please confirm|verify your email|"
    r"confirmez votre (inscription|abonnement|adresse)|confirmer votre inscription|"
    r"登録.*確認|メールアドレスの確認",
    re.I,
)


@dataclass
class ParsedEmail:
    message_id: str
    sender: str
    list_id: str | None
    subject: str
    date: datetime | None
    html: str | None
    text: str | None
    attachments: int = 0


@dataclass
class Segment:
    title: str
    summary: str
    url: str | None
    dropped_links: int = 0
    extra: dict[str, str] = field(default_factory=dict)


def parse_eml(raw: bytes) -> ParsedEmail:
    msg = message_from_bytes(raw, policy=policy.default)
    assert isinstance(msg, EmailMessage)
    html_part = msg.get_body(preferencelist=("html",))
    text_part = msg.get_body(preferencelist=("plain",))
    attachments = sum(1 for _ in msg.iter_attachments())
    list_id = msg.get("List-Id")
    return ParsedEmail(
        message_id=str(msg.get("Message-ID", "")).strip("<> ") or "unknown",
        sender=parseaddr(str(msg.get("From", "")))[1].lower(),
        list_id=str(list_id).strip() if list_id else None,
        subject=str(msg.get("Subject", "")).strip(),
        date=parse_datetime(str(msg.get("Date", "")) or None),
        html=html_part.get_content() if html_part is not None else None,
        text=text_part.get_content() if text_part is not None else None,
        attachments=attachments,
    )


def sender_allowed(parsed: ParsedEmail, allowed_senders: list[str], list_ids: list[str]) -> bool:
    """Exact address, or `@domain` wildcard; alternatively a matching List-Id header."""
    sender = parsed.sender
    for allowed in (a.lower() for a in allowed_senders):
        if sender == allowed or (allowed.startswith("@") and sender.endswith(allowed)):
            return True
    return bool(parsed.list_id) and any(lid in (parsed.list_id or "") for lid in list_ids)


def is_subscription_confirmation(parsed: ParsedEmail) -> bool:
    body = parsed.text or html_to_text(parsed.html)
    return bool(_CONFIRMATION.search(parsed.subject) or _CONFIRMATION.search(body[:2000]))


def clear_link(href: str | None) -> str | None:
    """Return the URL if it is a clear, final publisher URL; None for tracking links."""
    if not href or not href.startswith(("http://", "https://")):
        return None
    parts = urlsplit(href)
    host = parts.hostname or ""
    if _TRACKER_HOSTS.search(host) or _TRACKER_PATHS.search(parts.path):
        return None
    if any(
        k.lower() in _REDIRECT_PARAMS and v.startswith("http") for k, v in parse_qsl(parts.query)
    ):
        return None
    return href


def _clean_soup(markup: str) -> BeautifulSoup:
    soup = BeautifulSoup(markup, "lxml")
    for tag in soup(["script", "style", "head", "img", "noscript"]):
        tag.decompose()  # images include tracking pixels
    for node in soup.find_all(string=_FOOTER):
        block = node.find_parent(["p", "td", "div", "tr", "table"]) if node.parent else None
        if isinstance(block, Tag):
            block.decompose()
    return soup


def _first_clear_link(node: Tag) -> tuple[str | None, int]:
    dropped = 0
    for anchor in node.find_all("a", href=True):
        url = clear_link(str(anchor["href"]))
        if url:
            return url, dropped
        dropped += 1
    return None, dropped


def segment_digest(parsed: ParsedEmail) -> list[Segment]:
    """Rule-based digest segmentation: each h1-h3 heading opens an item; its summary is the
    following text up to the next heading. Falls back to one segment for the whole email."""
    if not parsed.html:
        return [single_segment(parsed)]
    soup = _clean_soup(parsed.html)
    headings = soup.find_all(["h1", "h2", "h3"])
    heading_ids = {id(h) for h in headings}
    segments: list[Segment] = []
    for heading in headings:
        title = collapse_whitespace(heading.get_text(" "))
        if len(title) < 8:
            continue
        url, dropped = _first_clear_link(heading)
        parts: list[str] = []
        for sibling in heading.find_all_next():
            if id(sibling) in heading_ids:
                break
            if sibling.name in ("p", "li"):
                parts.append(sibling.get_text(" "))
                if url is None:
                    url, more = _first_clear_link(sibling)
                    dropped += more
        segments.append(Segment(title, collapse_whitespace(" ".join(parts)), url, dropped))
    return segments or [single_segment(parsed)]


def single_segment(parsed: ParsedEmail) -> Segment:
    if parsed.html:
        soup = _clean_soup(parsed.html)
        body = collapse_whitespace(soup.get_text("\n"))
        url, dropped = _first_clear_link(soup)
    else:
        body, url, dropped = collapse_whitespace(parsed.text or ""), None, 0
    return Segment(parsed.subject or "(no subject)", body, url, dropped)

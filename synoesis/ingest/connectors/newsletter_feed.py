"""Newsletters received by Kill the Newsletter, read as Atom feeds (one feed per newsletter).

Each Atom entry is one e-mail (title = subject, content = HTML body). Confirmation and
administrative e-mails are never indexed: they go to quarantine, where the setup script can
pick their confirmation link. Feed URLs are semi-private: they only live in
`*.local.yaml` (git-ignored) and are never logged.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timedelta

import feedparser
from bs4 import BeautifulSoup

from synoesis.ingest.connectors.base import Connector, require
from synoesis.ingest.core.models import QuarantinedItem, RawItem, SourceConfig
from synoesis.ingest.extractors.email import (
    ParsedEmail,
    is_subscription_confirmation,
    segment_digest,
    sender_allowed,
    single_segment,
)
from synoesis.processing.normalize import parse_datetime

_ADMIN = re.compile(
    r"kill the newsletter|inbox created|feed created|welcome to|bienvenue|thanks for (signing|"
    r"subscribing)|merci (de|pour) votre inscription|you('| a)re (now )?subscribed|"
    r"unsubscribe(d)? (confirmation|success)|désinscription|manage your (preferences|"
    r"subscription)|reset your password|登録完了|配信停止",
    re.I,
)
_CONFIRM_TEXT = re.compile(r"confirm|verify|valider|confirmer|vérifier|確認|認証", re.I)


class StaleFeedError(RuntimeError):
    """No newsletter content for longer than NEWSLETTER_STALE_DAYS."""


def entry_email(entry: feedparser.FeedParserDict) -> ParsedEmail:
    html = ""
    for content in entry.get("content", []) or []:
        html = content.get("value", "") or html
    html = html or entry.get("summary", "")
    sender = (entry.get("author_detail") or {}).get("email") or entry.get("author", "")
    published = entry.get("published") or entry.get("updated")
    return ParsedEmail(
        message_id=str(entry.get("id", "")) or "unknown",
        sender=str(sender).lower(),
        list_id=None,
        subject=str(entry.get("title", "")).strip(),
        date=parse_datetime(published) if published else None,
        html=html or None,
        text=None,
    )


def is_administrative(email: ParsedEmail) -> bool:
    """Confirmation requests, welcome/unsubscribe notices and the feed's own creation notice."""
    if is_subscription_confirmation(email):
        return True
    body = BeautifulSoup(email.html or "", "lxml").get_text(" ")[:1500]
    return bool(_ADMIN.search(email.subject) or _ADMIN.search(body[:600]))


def confirmation_links(email: ParsedEmail) -> list[str]:
    """Links whose text (or URL) says confirm / verify / valider / confirmer."""
    soup = BeautifulSoup(email.html or "", "lxml")
    links = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"])
        if not href.startswith("https://"):
            continue
        if _CONFIRM_TEXT.search(anchor.get_text(" ")) or _CONFIRM_TEXT.search(href):
            links.append(href)
    return list(dict.fromkeys(links))


class NewsletterFeedConnector(Connector):
    kind = "newsletter_feed"
    channel = "newsletter"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "url")

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        assert self.cfg.url is not None
        response = self.ctx.get(str(self.cfg.url), retries=1)
        response.raise_for_status()
        feed = feedparser.parse(response.content)
        now = self.ctx.now()
        self.state.setdefault("first_seen", now.isoformat())
        seen = set(self.state.get("seen", []))
        content_entries = 0
        for entry in feed.entries[: self.cfg.max_items]:
            email = entry_email(entry)
            if is_administrative(email):
                if email.message_id not in seen:
                    self._quarantine(entry, email, "subscription_confirmation")
                    seen.add(email.message_id)
                continue
            if self.cfg.allowed_senders and not sender_allowed(email, self.cfg.allowed_senders, []):
                if email.message_id not in seen:
                    self._quarantine(entry, email, "unknown_sender")
                    seen.add(email.message_id)
                continue
            content_entries += 1
            if email.date:
                self.state["last_content_at"] = max(
                    self.state.get("last_content_at", ""), email.date.isoformat()
                )
            if email.message_id in seen:
                continue
            seen.add(email.message_id)
            yield from self._items(entry, email)
        self.state["seen"] = sorted(seen)[-500:]
        self._check_stale(now, content_entries)

    def _check_stale(self, now: datetime, content_entries: int) -> None:
        limit = timedelta(days=self.ctx.settings.newsletter_stale_days)
        last = self.state.get("last_content_at") or self.state["first_seen"]
        if now - datetime.fromisoformat(last) > limit:
            raise StaleFeedError(
                f"no newsletter for {limit.days} days ({content_entries} entries in the feed)"
            )

    def _raw(self, entry: feedparser.FeedParserDict, email: ParsedEmail) -> tuple[str, str]:
        body = f"Subject: {email.subject}\nFrom: {email.sender}\n\n{email.html or ''}"
        return self.ctx.store_raw(self.cfg.id, body.encode(), "text/html", ".html")

    def _quarantine(
        self, entry: feedparser.FeedParserDict, email: ParsedEmail, reason: str
    ) -> None:
        raw_ref, _ = self._raw(entry, email)
        self.ctx.quarantine(
            QuarantinedItem(
                source_id=self.cfg.id,
                reason=reason,
                raw_ref=raw_ref,
                details={
                    "subject": email.subject[:300],
                    "sender": email.sender,
                    "confirmation_links": confirmation_links(email)[:3],
                },
            )
        )

    def _items(self, entry: feedparser.FeedParserDict, email: ParsedEmail) -> Iterator[RawItem]:
        raw_ref, sha = self._raw(entry, email)
        segments = (
            segment_digest(email) if self.cfg.segment == "digest" else [single_segment(email)]
        )
        for index, seg in enumerate(segments):
            yield self.item(
                url=seg.url or f"newsletter://{self.cfg.id}/{email.message_id}#{index}",
                title=seg.title,
                summary=seg.summary if self.cfg.fulltext != "none" else None,
                published_at=email.date,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "subject": email.subject,
                    "sender": email.sender,
                    "segment_index": index,
                    "segments": len(segments),
                    "tracking_links_dropped": seg.dropped_links,
                },
            )

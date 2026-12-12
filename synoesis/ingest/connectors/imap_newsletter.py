"""Newsletters read over IMAP from a dedicated Gmail account (label `synoesis/<source>`).

Unknown senders and subscription confirmations go to quarantine, never to the index.
Tracking links are never followed; attachments are ignored."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Protocol

from imapclient import IMAPClient

from synoesis.ingest.connectors.base import Connector, require
from synoesis.ingest.core.models import HealthStatus, QuarantinedItem, RawItem, SourceConfig
from synoesis.ingest.extractors.email import (
    is_subscription_confirmation,
    parse_eml,
    segment_digest,
    sender_allowed,
    single_segment,
)

log = logging.getLogger(__name__)


class Mailbox(Protocol):
    def fetch_new(self, folder: str, after_uid: int, limit: int) -> Iterator[tuple[int, bytes]]: ...
    def close(self) -> None: ...


class IMAPMailbox:
    def __init__(self, host: str, user: str, password: str) -> None:
        self.client = IMAPClient(host, ssl=True, timeout=30)
        self.client.login(user, password)

    def fetch_new(self, folder: str, after_uid: int, limit: int) -> Iterator[tuple[int, bytes]]:
        self.client.select_folder(folder, readonly=True)
        uids = [u for u in self.client.search(["UID", f"{after_uid + 1}:*"]) if u > after_uid]
        for uid in sorted(uids)[:limit]:
            data = self.client.fetch([uid], [b"BODY.PEEK[]"])
            yield uid, data[uid][b"BODY[]"]

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.client.logout()


class IMAPNewsletterConnector(Connector):
    kind = "imap_newsletter"
    channel = "newsletter"
    mailbox_factory: Callable[[], Mailbox] | None = None

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        require(cfg, "mailbox_label")
        if not (cfg.allowed_senders or cfg.list_ids):
            raise ValueError(f"source {cfg.id!r} needs `allowed_senders` or `list_ids`")

    def _open(self) -> Mailbox | None:
        if self.mailbox_factory is not None:
            return self.mailbox_factory()
        settings = self.ctx.settings
        password = settings.imap_password.get_secret_value()
        if not (settings.imap_user and password):
            return None
        return IMAPMailbox(settings.imap_host, settings.imap_user, password)

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        mailbox = self._open()
        if mailbox is None:
            log.warning("IMAP credentials not set: newsletter source %s skipped", self.cfg.id)
            return
        try:
            last_uid = int(self.state.get("last_uid", 0))
            for uid, raw in mailbox.fetch_new(
                self.cfg.mailbox_label or "", last_uid, self.cfg.max_items
            ):
                yield from self.process_message(raw)
                self.state["last_uid"] = max(uid, int(self.state.get("last_uid", 0)))
        finally:
            mailbox.close()

    def process_message(self, raw: bytes) -> Iterator[RawItem]:
        raw_ref, sha = self.ctx.store_raw(self.cfg.id, raw, "message/rfc822", ".eml")
        parsed = parse_eml(raw)
        details = {
            "sender": parsed.sender,
            "subject": parsed.subject,
            "message_id": parsed.message_id,
        }
        if not sender_allowed(parsed, self.cfg.allowed_senders, self.cfg.list_ids):
            self.ctx.quarantine(
                QuarantinedItem(
                    source_id=self.cfg.id, reason="unknown_sender", raw_ref=raw_ref, details=details
                )
            )
            return
        if is_subscription_confirmation(parsed):
            self.ctx.quarantine(
                QuarantinedItem(
                    source_id=self.cfg.id,
                    reason="subscription_confirmation",
                    raw_ref=raw_ref,
                    details=details,
                )
            )
            return
        segments = (
            segment_digest(parsed) if self.cfg.segment == "digest" else [single_segment(parsed)]
        )
        for index, seg in enumerate(segments):
            yield self.item(
                url=seg.url or f"newsletter://{self.cfg.id}/{parsed.message_id}#{index}",
                title=seg.title,
                summary=seg.summary if self.cfg.fulltext != "none" else None,
                published_at=parsed.date,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    **details,
                    "segment_index": index,
                    "segments": len(segments),
                    "tracking_links_dropped": seg.dropped_links,
                    "attachments_ignored": parsed.attachments,
                },
            )

    def healthcheck(self) -> HealthStatus:
        settings = self.ctx.settings
        if self.mailbox_factory is None and not (
            settings.imap_user and settings.imap_password.get_secret_value()
        ):
            return HealthStatus(source_id=self.cfg.id, ok=False, detail="IMAP credentials not set")
        return super().healthcheck()

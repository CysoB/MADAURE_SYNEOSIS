"""Recent articles read again at their source, about 6 h then 24 h after publication.

A conditional request, under the robots rules and pace of the collection. A refusal ends the
checks of the article: it is respected, not worked around. Only title and description are
compared: the text of the press is not kept (rights)."""

from __future__ import annotations

import difflib
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import exists, select
from sqlalchemy.orm.attributes import flag_modified

from synoesis.core.db import session_scope
from synoesis.core.models import Claim, Document, Source
from synoesis.ingest.connectors.base import (
    IngestContext,
    RobotsDisallowed,
    RobotsUnreachable,
    build_context,
)
from synoesis.ingest.core.models import RawItem
from synoesis.ingest.core.runner import IngestServices, config_from_row
from synoesis.ingest.extractors.article import extract_article
from synoesis.processing.pipeline import RECHECK_AFTER_H
from synoesis.processing.revision import retract
from synoesis.processing.sanitize import sanitize

log = logging.getLogger(__name__)
GONE = "page supprimée par la source"
TOO_LATE = timedelta(hours=48)
MARK = "recheck"


def _due(limit: int) -> list[Any]:
    """Articles whose claims are in use, the latest first; the others are let go."""
    now = datetime.now(UTC)
    with session_scope(readonly=True) as session:
        return list(
            session.scalars(
                select(Document.id)
                .where(
                    Document.recheck_at <= now, Document.recheck_at > now - TOO_LATE,
                    Document.retracted_at.is_(None),
                    exists().where(Claim.document_id == Document.id),
                )
                .order_by(Document.recheck_at.desc())
                .limit(limit)
            )
        )  # fmt: skip


def _same(a: str | None, b: str | None) -> bool:
    left, right = (" ".join((x or "").casefold().split()) for x in (a, b))
    return left == right or difflib.SequenceMatcher(None, left, right).ratio() >= 0.95


def corrected(
    document: Document, page: dict[str, str], seen: dict[str, Any], modified: datetime | None
) -> dict[str, str] | None:
    """New title and summary when the source changed them, or None. The first visit only
    knows the date of modification that the page gives; the second compares two visits."""
    title, summary = document.title, document.summary or ""
    if before := seen.get("page"):
        if not _same(before.get("title"), page["title"]) and page["title"]:
            title = page["title"]
        if not _same(before.get("description"), page["description"]) and page["description"]:
            summary = page["description"]
    elif modified and document.published_at and modified > document.published_at:
        close = difflib.SequenceMatcher(
            None, title.casefold(), page["title"].casefold()
        ).ratio()  # another title altogether is often that of the site, not of the article
        if 0.4 < close < 0.9:
            title = page["title"]
    changed = title != document.title or summary != (document.summary or "")
    return {"title": title, "summary": summary} if changed else None


def _next(document: Document, now: datetime) -> datetime | None:
    if document.published_at is None:
        return None
    last = document.published_at + timedelta(hours=RECHECK_AFTER_H[-1])
    return last if last > now + timedelta(hours=1) else None


def check_one(ctx: IngestContext, services: IngestServices, key: Any) -> str:
    with session_scope(readonly=True) as session:
        row = session.get(Document, key)
        if row is None:
            return "absent"
        url, seen = row.url, dict((row.meta or {}).get(MARK) or {})
    headers = {
        name: seen[field]
        for name, field in (("If-None-Match", "etag"), ("If-Modified-Since", "last_modified"))
        if seen.get(field)
    }
    status, page, modified = 0, {"title": "", "description": ""}, None
    try:
        answer = ctx.get(url, headers=headers or None, check_robots=True, retries=0)
        status = answer.status_code
        if status == 200:
            found = extract_article(answer.text[:2_000_000], url, want_text=False)
            page = {
                "title": sanitize(found.title).text[:500],
                "description": sanitize(found.description).text[:2000],
            }
            modified = found.modified_at
            seen["etag"] = answer.headers.get("etag", "")
            seen["last_modified"] = answer.headers.get("last-modified", "")
    except RobotsDisallowed:
        status = -1
    except RobotsUnreachable:
        log.info("recheck put off: robots.txt does not answer")
    except httpx.HTTPError as exc:
        log.info("recheck failed: %s", type(exc).__name__)
    now = datetime.now(UTC)
    seen["at"], seen["status"] = now.isoformat(timespec="seconds"), status
    with session_scope() as session:
        document = session.get(Document, key)
        if document is None:
            return "absent"
        # No answer at all: asked again in two hours, the article is not let go for it.
        document.recheck_at = _next(document, now) if status else now + timedelta(hours=2)
        if status in (404, 410):
            seen["missing"] = int(seen.get("missing", 0)) + 1
            document.meta = {**(document.meta or {}), MARK: seen}
            if status == 410 or seen["missing"] >= 2:
                retract(session, document, GONE)
                return "retiré"
            document.recheck_at = now + timedelta(hours=1)  # a passing fault, or a removal?
            return "introuvable"
        if status in (-1, 401, 403, 451):
            document.recheck_at = None
        change = corrected(document, page, seen, modified) if status == 200 else None
        if status == 200:
            seen["page"] = page
        document.meta = {**(document.meta or {}), MARK: seen}
        flag_modified(document, "meta")
        if change is None:
            return {200: "inchangé", 304: "inchangé"}.get(
                status, "panne" if status == 0 or status >= 500 else "refusé"
            )
        source = session.get(Source, document.source_id)
        assert source is not None
        item = RawItem(
            source_id=document.source_id, channel=document.channel, url=document.url,
            title=change["title"], summary=change["summary"] or None, text=document.text,
            published_at=document.published_at, raw_ref=document.raw_ref,
            sha256=document.raw_sha256, connector_version=document.connector_version,
            language=document.language, content_policy=document.content_policy,
            robots_allowed=True,
        )  # fmt: skip
        session.flush()
        services.processor.process(session, [item], config_from_row(source))
        return "modifié"


def recheck(services: IngestServices, limit: int) -> dict[str, int]:
    keys = _due(limit)
    counts: Counter[str] = Counter()
    if keys:
        ctx = build_context(services.settings, services.store, transport=services.transport)
        try:
            for key in keys:
                try:
                    counts[check_one(ctx, services, key)] += 1
                except Exception:
                    log.exception("recheck of a document failed")
                    counts["erreur"] += 1
        finally:
            ctx.http.close()
    return dict(counts)

"""Kill the Newsletter feeds and ReliefWeb RSS, parsed from fixtures."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from helpers import FakeWeb, fixture_bytes, source

from synoesis.ingest.connectors.newsletter_feed import (
    NewsletterFeedConnector,
    confirmation_links,
    entry_email,
)
from synoesis.ingest.connectors.rss import RSSConnector

FEED = "https://ktn.example/feeds/abc123.xml"


def test_ktn_feed_indexes_issues_and_quarantines_admin_mail(
    web: FakeWeb, make_ctx: Callable[[], tuple[Any, list[Any]]]
) -> None:
    web.add(FEED, fixture_bytes("ktn_feed.xml"))
    ctx, quarantined = make_ctx()
    ctx.now = lambda: datetime(2026, 12, 12, 10, tzinfo=UTC)
    cfg = source(id="nl-example", kind="newsletter_feed", url=FEED, language="en", segment="digest")
    items = list(NewsletterFeedConnector(cfg, ctx).fetch(None))

    titles = [i.title for i in items]
    assert titles == [
        "Algeria signs new gas deal with Italy",
        "Sahel leaders meet in Niamey",
        "Suez Canal transits edge up",
    ]
    assert all(i.channel == "newsletter" for i in items)
    assert all("confirm" not in (i.title + (i.summary or "")).lower() for i in items)
    assert all("example-tracker" not in i.url for i in items)
    # Creation notice and confirmation request: quarantined, never indexed.
    assert sorted(q.reason for q in quarantined) == ["subscription_confirmation"] * 2
    links = [link for q in quarantined for link in q.details["confirmation_links"]]
    assert links == ["https://news.example.org/subscribe/confirm?token=t0k"]


def test_confirmation_link_detection_ignores_other_links() -> None:
    import feedparser

    feed = feedparser.parse(fixture_bytes("ktn_feed.xml"))
    confirm = entry_email(feed.entries[1])
    assert confirmation_links(confirm) == ["https://news.example.org/subscribe/confirm?token=t0k"]
    assert confirmation_links(entry_email(feed.entries[2])) == []


def test_reliefweb_rss_is_parsed(
    web: FakeWeb, make_ctx: Callable[[], tuple[Any, list[Any]]]
) -> None:
    url = "https://reliefweb.int/updates/rss.xml"
    web.add(url, fixture_bytes("reliefweb_rss.xml"))
    ctx, _ = make_ctx()
    cfg = source(id="reliefweb-rss-updates", url=url, language="en", reliability="B")
    items = list(RSSConnector(cfg, ctx).fetch(None))
    assert [i.title for i in items] == [
        "Algeria: Floods - Dec 2026",
        "Mali: Humanitarian Situation Report - 10 December 2026",
    ]
    assert items[0].url == "https://reliefweb.int/disaster/fl-2026-000123-dza"
    assert items[0].published_at == datetime(2026, 12, 11, 14, 20, tzinfo=UTC)

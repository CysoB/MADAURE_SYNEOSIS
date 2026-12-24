"""One test per connector on recorded fixtures, plus robots.txt and content policy."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from helpers import FakeWeb, fixture_bytes, source

from synoesis.ingest.connectors.api.emsc import ENDPOINT as EMSC_ENDPOINT
from synoesis.ingest.connectors.api.emsc import EMSCConnector
from synoesis.ingest.connectors.api.gdelt import ENDPOINT as GDELT_ENDPOINT
from synoesis.ingest.connectors.api.gdelt import GDELTConnector
from synoesis.ingest.connectors.base import IngestContext
from synoesis.ingest.connectors.google_news import GoogleNewsConnector
from synoesis.ingest.connectors.imap_newsletter import IMAPNewsletterConnector
from synoesis.ingest.connectors.rss import RSSConnector
from synoesis.ingest.connectors.scrape import ScrapeConnector
from synoesis.ingest.connectors.sitemap import SitemapConnector
from synoesis.ingest.core.models import QuarantinedItem

CtxFactory = Callable[[], tuple[IngestContext, list[QuarantinedItem]]]
FEED = "https://presse.example.org/rss"


def test_rss_items_raw_storage_and_conditional_requests(web: FakeWeb, make_ctx: CtxFactory) -> None:
    calls = {"n": 0}

    def feed(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=fixture_bytes("rss_feed.xml"), headers={"ETag": '"v1"'})

    web.routes[FEED] = feed
    ctx, _ = make_ctx()
    connector = RSSConnector(source(), ctx)
    items = list(connector.fetch(since=datetime(2025, 1, 1, tzinfo=UTC)))

    assert [i.title for i in items] == [
        "Alger accueille un sommet sur l'énergie au Maghreb",
        "Inondations dans le sud de l'Espagne",
    ]  # old item skipped
    first = items[0]
    assert first.published_at == datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
    assert first.raw_ref.startswith("bronze/test-src/") and first.raw_ref.endswith(
        f"{first.sha256}.xml"
    )
    assert ctx.store.exists(first.raw_ref)
    assert first.text is None  # metadata_only by default
    assert ctx.http.headers["user-agent"].endswith("contact:tests@example.org")

    # Second run: the ETag is sent back and a 304 yields nothing.
    again = RSSConnector(source(), ctx, state=connector.state)
    assert list(again.fetch(None)) == []
    assert calls["n"] == 2


def test_google_news_query_title_and_publisher_resolution(
    web: FakeWeb, make_ctx: CtxFactory
) -> None:
    web.add("https://news.google.com/rss/search", fixture_bytes("google_news.xml"))
    cfg = source(
        kind="google_news", url=None, query="Algérie when:1d", hl="fr", gl="DZ", ceid="DZ:fr"
    )
    ctx, _ = make_ctx()
    items = list(GoogleNewsConnector(cfg, ctx).fetch(None))

    search = next(r for r in web.requests if r.url.path != "/robots.txt")
    assert search.url.params["q"] == "Algérie when:1d"
    assert search.url.params["ceid"] == "DZ:fr"
    decoded, opaque = items
    assert decoded.url == "https://www.elwatan-dz.com/article-123.html"
    assert decoded.title == "Le gouvernement algérien annonce un plan pour l'eau"
    assert decoded.metadata["url_resolved"] is True
    assert opaque.url.startswith("https://news.google.com/")  # kept, never guessed
    assert opaque.metadata["publisher_url"] == "https://www.tsa-algerie.com"
    assert opaque.metadata["url_resolved"] is False


def test_sitemap_news_and_robots_decision(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add("https://journal.example.dz/robots.txt", fixture_bytes("robots_sitemap.txt"))
    web.add("https://journal.example.dz/sitemap-news.xml", fixture_bytes("sitemap_news.xml"))
    cfg = source(kind="sitemap", url="https://journal.example.dz/sitemap-news.xml")
    ctx, _ = make_ctx()
    items = list(SitemapConnector(cfg, ctx).fetch(None))

    assert items[0].title == "Réunion du Conseil des ministres"
    assert items[0].published_at == datetime(2026, 12, 11, 9, 15, tzinfo=UTC)
    assert items[0].robots_allowed is True
    assert items[1].robots_allowed is False  # /private/ is disallowed: recorded on the item


def test_scrape_metadata_only_by_default(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add("https://site.example.org/robots.txt", "User-agent: *\nAllow: /\n")
    web.add("https://site.example.org/monde/article-42", fixture_bytes("article.html"))
    cfg = source(kind="scrape", url=None, urls=["https://site.example.org/monde/article-42"])
    ctx, _ = make_ctx()
    (item,) = list(ScrapeConnector(cfg, ctx).fetch(None))

    assert item.title == "Le Niger rouvre sa frontière avec le Bénin"  # JSON-LD wins over OG
    assert item.summary == "Décision annoncée mardi par Niamey."
    assert item.published_at == datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    assert item.url == "https://site.example.org/monde/article-42"
    assert item.metadata["author"] == "A. Auteur"
    assert item.text is None and item.content_policy == "metadata_only"


def test_scrape_fulltext_only_when_allowed(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add("https://site.example.org/robots.txt", "")
    web.add("https://site.example.org/monde/article-42", fixture_bytes("article.html"))
    cfg = source(
        kind="scrape",
        url=None,
        urls=["https://site.example.org/monde/article-42"],
        fulltext="allowed",
    )
    ctx, _ = make_ctx()
    (item,) = list(ScrapeConnector(cfg, ctx).fetch(None))
    assert item.text and "port de Cotonou" in item.text


def test_scrape_respects_robots_txt(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add("https://site.example.org/robots.txt", fixture_bytes("robots_disallow_all.txt"))
    web.add("https://site.example.org/monde/article-42", fixture_bytes("article.html"))
    cfg = source(kind="scrape", url=None, urls=["https://site.example.org/monde/article-42"])
    ctx, _ = make_ctx()
    assert list(ScrapeConnector(cfg, ctx).fetch(None)) == []
    assert web.requested_paths() == ["/robots.txt"]  # the page itself was never requested


def _newsletter(ctx: IngestContext) -> IMAPNewsletterConnector:
    cfg = source(
        kind="imap_newsletter",
        url=None,
        mailbox_label="synoesis/lemonde",
        allowed_senders=["@info.lemonde.fr"],
        segment="digest",
    )
    return IMAPNewsletterConnector(cfg, ctx)


def test_newsletter_digest_is_segmented_without_following_links(
    web: FakeWeb, make_ctx: CtxFactory
) -> None:
    ctx, quarantined = make_ctx()
    items = list(_newsletter(ctx).process_message(fixture_bytes("newsletter_digest.eml")))

    assert [i.title for i in items] == [
        "Soudan : la trêve humanitaire prolongée",
        "Japon : le gouvernement présente son budget",
        "Chili : second tour de l'élection présidentielle",
    ]
    # Tracking links are dropped; clear publisher URLs are kept.
    assert items[0].url == "https://www.lemonde.fr/afrique/article/2026/12/10/soudan-treve_1.html"
    assert items[0].metadata["tracking_links_dropped"] == 1
    assert items[1].url.startswith("newsletter://")
    assert items[2].url.endswith("chili-election_2.html")
    assert "Se désabonner" not in (items[2].summary or "")
    assert items[0].metadata["attachments_ignored"] == 1
    assert items[0].raw_ref.endswith(".eml") and ctx.store.exists(items[0].raw_ref)
    assert web.requests == [] and quarantined == []


def test_newsletter_unknown_sender_and_confirmation_are_quarantined(make_ctx: CtxFactory) -> None:
    ctx, quarantined = make_ctx()
    connector = _newsletter(ctx)
    assert list(connector.process_message(fixture_bytes("newsletter_unknown.eml"))) == []
    assert list(connector.process_message(fixture_bytes("newsletter_confirm.eml"))) == []
    assert [q.reason for q in quarantined] == ["unknown_sender", "subscription_confirmation"]
    assert all(ctx.store.exists(q.raw_ref) for q in quarantined)  # .eml kept as evidence


def test_gdelt_recorded_response(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add(
        GDELT_ENDPOINT,
        fixture_bytes("gdelt_artlist.json"),
        headers={"content-type": "application/json"},
    )
    ctx, _ = make_ctx()
    cfg = source(kind="gdelt", url=None, query="(Algeria OR Mali)", language="en")
    items = list(GDELTConnector(cfg, ctx).fetch(None))

    assert web.requests[0].url.params["mode"] == "ArtList"
    assert ctx.limiter.overrides["api.gdeltproject.org"] >= 5.0
    assert items[0].language == "fr" and items[0].published_at == datetime(
        2026, 12, 11, 8, 15, tzinfo=UTC
    )
    assert items[0].metadata["publisher_country"] == "DZ"


def test_emsc_recorded_response(web: FakeWeb, make_ctx: CtxFactory) -> None:
    web.add(
        EMSC_ENDPOINT,
        fixture_bytes("emsc_query.json"),
        headers={"content-type": "application/json"},
    )
    ctx, _ = make_ctx()
    items = list(EMSCConnector(source(kind="emsc", url=None, language="en"), ctx).fetch(None))

    turkey = items[0]
    assert turkey.title == "Earthquake M5.2 - Western Turkey"
    assert turkey.country == "TR"
    assert turkey.event_time == datetime(2026, 12, 11, 9, 5, 42, 100000, tzinfo=UTC)
    assert turkey.published_at != turkey.event_time  # distinct dates are kept

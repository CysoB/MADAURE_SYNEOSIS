"""List pages: only the articles of the site, each one once."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from synoesis.core.config import Settings
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.connectors.listing import article_links, day_in_address
from synoesis.ingest.connectors.scrape import printed_day
from synoesis.ingest.core.registry import build_connector, parse_entry

PAGE = """<a href="/a/20261226/one.html">1</a><a class='x' href='../a/20261225/two.html'>2</a>
<a href="/a/20261226/one.html">again</a><a href="https://other.example/a/20261226/x.html">no</a>
<a href="/login">no</a>"""


def _site(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /a/20261225/")
    if path == "/list/":
        return httpx.Response(200, text=PAGE)
    return httpx.Response(200, text="<html><head><title>Port reopens</title></head></html>")


def _connector(state: dict[str, Any], page: str = "https://site.example/list/") -> Any:
    entry = {
        "id": "site", "kind": "listing", "url": page, "language": "en",
        "params": {"article": r"/a/\d{8}/\w+\.html$"},
    }  # fmt: skip
    settings = Settings(_env_file=None, domain_min_interval_s=0)  # type: ignore[call-arg]
    ctx = build_context(
        settings, MemoryObjectStore(), transport=httpx.MockTransport(_site), sleep=lambda s: None
    )
    return build_connector(parse_entry(entry), ctx, state)


def test_only_the_articles_of_the_site() -> None:
    found = article_links(PAGE, "https://site.example/list/", r"/a/\d{8}/\w+\.html$")
    assert found == [
        "https://site.example/a/20261226/one.html",
        "https://site.example/a/20261225/two.html",
    ]


def test_an_article_is_read_once_and_robots_are_kept() -> None:
    connector = _connector({})
    items = list(connector.fetch(None))
    assert [i.url.rsplit("/", 1)[-1] for i in items] == ["one.html"]  # the other is forbidden
    assert items[0].published_at is not None and items[0].published_at.day == 26
    assert list(_connector(connector.state).fetch(None)) == []


def test_a_page_without_articles_is_a_failure() -> None:
    with pytest.raises(ValueError, match="no article"):
        list(_connector({}, "https://site.example/other/").fetch(None))


def test_no_day_is_invented() -> None:
    assert day_in_address("https://x.example/a/20269999/b") is None


@pytest.mark.parametrize(
    ("page", "day"),
    [('<span class="date">26/December/2026 03:32 PM</span>', 26), ("<p>nothing</p>", None),
     ('<span class="date">soon</span>', None)],
)  # fmt: skip
def test_the_day_printed_in_a_page(page: str, day: int | None) -> None:
    found = printed_day(page, 'date">([^<]+)<')
    assert (found.day if found else None) == day

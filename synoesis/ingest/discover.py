"""Find the feed a site declares, after reading its robots.txt.

Order: `<link rel="alternate">` of the home page, the usual feed paths, then the news sitemap
announced by robots.txt. A path the site refuses is reported, never fetched; nothing here
pretends to be a browser.
"""

from __future__ import annotations

import calendar
import re
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx
from bs4 import BeautifulSoup

from synoesis.core.netguard import public_transport
from synoesis.ingest.core.robots import RobotsCache

COMMON_PATHS = ("/feed", "/rss", "/feed/", "/rss.xml", "/feed.xml", "/index.xml")
FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml"}
SKIP = re.compile(r"comments?/feed|/comments|oembed|wp-json", re.I)
MAX_FEEDS_TRIED = 6


@dataclass
class Discovery:
    site: str
    status: str = "no_feed"  # ok, blocked_robots, refused, unreachable, no_feed, stale
    feed: str | None = None
    kind: str = "rss"
    items: int = 0
    newest: str | None = None
    language: str | None = None
    title: str | None = None
    detail: str = ""
    blocked: list[str] = field(default_factory=list)


def alternates(markup: str, base: str) -> list[str]:
    soup = BeautifulSoup(markup, "lxml")
    found = []
    for link in soup.find_all("link", href=True):
        rel: Any = link.get("rel") or []
        if "alternate" in rel and str(link.get("type", "")).lower() in FEED_TYPES:
            url = urljoin(base, str(link["href"]))
            if not SKIP.search(url):
                found.append(url)
    return list(dict.fromkeys(found))


def read_feed(
    data: bytes, detect: Callable[[str], str | None], now: datetime | None = None
) -> dict[str, Any] | None:
    """Items, newest date and dominant language of a feed; None when it is not one."""
    parsed = feedparser.parse(data)
    if not parsed.entries:
        return None
    dates = [
        datetime.fromtimestamp(calendar.timegm(stamp), UTC)
        for e in parsed.entries
        if (stamp := e.get("published_parsed") or e.get("updated_parsed"))
    ]
    now = now or datetime.now(UTC)
    dates = [d for d in dates if d <= now]
    languages = Counter(detect(e.get("title", "")) for e in parsed.entries[:20])
    return {
        "items": len(parsed.entries),
        "newest": max(dates).isoformat() if dates else None,
        "language": languages.most_common(1)[0][0],
        "title": str(parsed.feed.get("title", ""))[:120],
    }


def read_news_sitemap(data: bytes, detect: Callable[[str], str | None]) -> dict[str, Any] | None:
    """Only the news convention is useful here: a plain sitemap carries no title."""
    soup = BeautifulSoup(data, "xml")
    titles = [t.get_text(strip=True) for t in soup.find_all("title")]
    if not titles:
        return None
    dates = [t.get_text(strip=True) for t in soup.find_all("publication_date")]
    languages = Counter(detect(t) for t in titles[:20])
    return {
        "items": len(titles),
        "newest": max(dates, default=None),
        "language": languages.most_common(1)[0][0],
    }


def discover(
    site: str,
    client: httpx.Client,
    robots: RobotsCache,
    detect: Callable[[str], str | None],
    delay_s: float = 0.6,
    max_age_days: int = 14,
) -> Discovery:
    out = Discovery(site)
    base = f"{urlsplit(site).scheme}://{urlsplit(site).netloc}"

    def get(url: str) -> httpx.Response | None:
        if not robots.allowed(url):
            if robots.readable(url):
                out.blocked.append(url)
            else:
                out.detail = "robots.txt unreachable"
            return None
        time.sleep(delay_s)
        try:
            return client.get(url, follow_redirects=True)
        except httpx.HTTPError as exc:
            out.detail = type(exc).__name__
            return None

    candidates: list[str] = []
    if re.search(r"rss|feed|\.xml|/rdf", urlsplit(site).path + urlsplit(site).query, re.I):
        candidates.append(site)
    else:
        home = get(site)
        if home is None:
            out.status = "blocked_robots" if out.blocked else "unreachable"
            return out
        if home.status_code >= 400:
            out.status, out.detail = "refused", f"HTTP {home.status_code}"
            return out
        candidates += alternates(home.text, str(home.url))
        candidates += [base + path for path in COMMON_PATHS]
    statuses: list[int] = []
    stale: Discovery | None = None
    for url in list(dict.fromkeys(candidates))[:MAX_FEEDS_TRIED]:
        response = get(url)
        if response is None:
            continue
        if response.status_code >= 400:
            statuses.append(response.status_code)
            continue
        found = read_feed(response.content, detect)
        if not found:
            continue
        newest = found["newest"]
        fresh = newest and (datetime.now(UTC) - datetime.fromisoformat(newest)).days <= max_age_days
        result = Discovery(site, "ok" if fresh else "stale", url, blocked=out.blocked, **found)
        if fresh:
            return result
        stale = stale or result
    for url in [u for u in robots.sitemaps(site) if "news" in u.lower()][:2]:
        response = get(url)
        if response is None or response.status_code >= 400:
            continue
        if found := read_news_sitemap(response.content, detect):
            return Discovery(site, "ok", url, "sitemap", blocked=out.blocked, **found)
    if stale:
        return stale
    if out.blocked:
        out.status = "blocked_robots"
    elif statuses and all(s in (401, 403, 429, 503) for s in statuses):
        out.status, out.detail = "refused", f"HTTP {statuses[0]}"
    return out


def discover_many(
    sites: list[str], user_agent: str, detect: Callable[[str], str | None], workers: int = 8
) -> list[dict[str, Any]]:
    """One worker per site: a host never receives two requests at once."""
    with httpx.Client(
        headers={"User-Agent": user_agent}, timeout=12, transport=public_transport()
    ) as client:
        robots = RobotsCache(client, user_agent)

        def one(site: str) -> dict[str, Any]:
            try:
                return asdict(discover(site, client, robots, detect))
            except Exception as exc:
                return asdict(Discovery(site, "unreachable", detail=type(exc).__name__))

        with ThreadPoolExecutor(workers) as pool:
            return list(pool.map(one, sites))

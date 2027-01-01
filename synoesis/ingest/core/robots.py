"""robots.txt cache. The decision is recorded on each item (`robots_allowed`)."""

from __future__ import annotations

import time
from collections.abc import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

UNREACHABLE_S = 300  # asked again soon: a site that is down is not a site that refuses


class RobotsDisallowed(Exception):
    """The publisher refuses this address to robots."""


class RobotsUnreachable(Exception):
    """robots.txt did not answer: the page is left alone, but nobody refused anything."""


class RobotsCache:
    def __init__(
        self,
        client: httpx.Client,
        user_agent: str,
        ttl_s: int = 6 * 3600,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.user_agent = user_agent
        self.ttl_s = ttl_s
        self._clock = clock
        self._cache: dict[str, tuple[float, RobotFileParser | None, bool]] = {}

    def _load(self, base: str) -> tuple[RobotFileParser | None, bool]:
        """Returns (parser, default_allow). 4xx -> everything allowed (RFC 9309);
        5xx / network error -> everything disallowed (conservative)."""
        try:
            response = self.client.get(f"{base}/robots.txt", follow_redirects=True)
        except httpx.HTTPError:
            return None, False
        if response.status_code >= 500:
            return None, False
        if response.status_code >= 400:
            return None, True
        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        return parser, True

    def readable(self, url: str) -> bool:
        """False when robots.txt could not be read at all: nothing is fetched then, but the
        publisher did not refuse anything either."""
        self.allowed(url)
        parts = urlsplit(url)
        _, parser, default = self._cache[f"{parts.scheme}://{parts.netloc}"]
        return parser is not None or default

    def check(self, url: str) -> None:
        """Raises `RobotsDisallowed` when the publisher refuses, `RobotsUnreachable` when it
        could not be asked. Nothing is fetched in either case."""
        if self.allowed(url):
            return
        raise RobotsDisallowed(url) if self.readable(url) else RobotsUnreachable(url)

    def sitemaps(self, url: str) -> list[str]:
        self.allowed(url)
        parts = urlsplit(url)
        parser = self._cache[f"{parts.scheme}://{parts.netloc}"][1]
        return (parser.site_maps() or []) if parser else []

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        cached = self._cache.get(base)
        if cached is None or self._clock() - cached[0] > (
            self.ttl_s if cached[1] is not None or cached[2] else min(self.ttl_s, UNREACHABLE_S)
        ):
            parser, default = self._load(base)
            cached = (self._clock(), parser, default)
            self._cache[base] = cached
        _, parser, default = cached
        if parser is None:
            return default
        return parser.can_fetch(self.user_agent, url)

"""Test helpers shared by unit and integration tests (no network: HTTP from fixtures)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from synoesis.ingest.core.models import SourceConfig

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


Handler = httpx.Response | Callable[[httpx.Request], httpx.Response]


class FakeWeb:
    """Routes keyed by full URL, or by URL without query string."""

    def __init__(self) -> None:
        self.routes: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []

    def add(
        self,
        url: str,
        body: bytes | str = b"",
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        content = body.encode() if isinstance(body, str) else body
        self.routes[url] = httpx.Response(status, content=content, headers=headers or {})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        parts = urlsplit(url)
        route = self.routes.get(url) or self.routes.get(
            f"{parts.scheme}://{parts.netloc}{parts.path}"
        )
        if route is None:
            return httpx.Response(404)
        return route(request) if callable(route) else route

    def requested_paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def source(**overrides: Any) -> SourceConfig:
    data: dict[str, Any] = {
        "id": "test-src",
        "kind": "rss",
        "language": "fr",
        "url": "https://presse.example.org/rss",
    }
    data.update(overrides)
    return SourceConfig.model_validate(data)

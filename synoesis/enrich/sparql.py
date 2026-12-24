"""Read-only SPARQL on Wikidata: cached in PostgreSQL, one request at a time, slow on purpose."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy.orm import Session

from synoesis.core.models import WikidataCache

ENDPOINT = "https://query.wikidata.org/sparql"


class SparqlClient:
    def __init__(
        self,
        user_agent: str,
        min_interval_s: float = 3.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/sparql-results+json"},
            timeout=65,
            transport=transport,
        )
        self.min_interval_s, self._sleep = min_interval_s, sleep
        self._last = 0.0
        self._lock = threading.Lock()

    def query(self, text: str) -> list[dict[str, str]]:
        with self._lock:
            delay = self._last + self.min_interval_s - time.monotonic()
            if delay > 0:
                self._sleep(delay)
            response = self.http.get(ENDPOINT, params={"query": text})
            if response.status_code == 429:
                self._sleep(min(60.0, float(response.headers.get("retry-after") or 30)))
                response = self.http.get(ENDPOINT, params={"query": text})
            self._last = time.monotonic()
        response.raise_for_status()
        return [
            {name: cell["value"] for name, cell in row.items()}
            for row in response.json()["results"]["bindings"]
        ]


def cached_query(session: Session, client: SparqlClient, text: str) -> list[dict[str, str]]:
    key = "sparql|" + hashlib.sha256(" ".join(text.split()).encode()).hexdigest()
    row = session.get(WikidataCache, key)
    if row is None:
        payload: list[Any] = client.query(text)
        row = WikidataCache(key=key, payload=payload)
        session.add(row)
        session.flush()
    return list(row.payload)

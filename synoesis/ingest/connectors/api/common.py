"""Shared helper for JSON API connectors: fetch, store the raw response, decode."""

from __future__ import annotations

from typing import Any

from synoesis.ingest.connectors.base import Connector


def fetch_json(connector: Connector, url: str, backoff_s: float = 2.0) -> tuple[Any, str, str]:
    """Return (decoded JSON or None on 204, raw_ref, sha256)."""
    response = connector.ctx.get(url, backoff_s=backoff_s)
    response.raise_for_status()
    raw_ref, sha = connector.ctx.store_raw(
        connector.cfg.id, response.content, "application/json", ".json"
    )
    if response.status_code == 204 or not response.content.strip():
        return None, raw_ref, sha
    content_type = response.headers.get("content-type", "")
    if "json" not in content_type and not response.content.lstrip().startswith((b"{", b"[")):
        raise ValueError(f"non-JSON response: {response.text[:200]!r}")
    return response.json(), raw_ref, sha

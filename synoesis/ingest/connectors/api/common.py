"""Shared helper for JSON API connectors: fetch, store the raw response, decode."""

from __future__ import annotations

from typing import Any

from synoesis.ingest.connectors.base import Connector


def fetch_json(connector: Connector, url: str, backoff_s: float = 2.0) -> tuple[Any, str, str]:
    """Return (decoded JSON or None on 204/304, raw_ref, sha256)."""
    seen = connector.state.get("validator") or {}
    conditional = {}
    if seen.get("url") == url:
        conditional = {
            name: seen[key]
            for name, key in (("If-None-Match", "etag"), ("If-Modified-Since", "last_modified"))
            if seen.get(key)
        }
    response = connector.ctx.get(url, headers=conditional or None, backoff_s=backoff_s)
    if response.status_code == 304:
        return None, "", ""
    response.raise_for_status()
    connector.state["validator"] = {
        "url": url,
        "etag": response.headers.get("etag", ""),
        "last_modified": response.headers.get("last-modified", ""),
    }
    raw_ref, sha = connector.ctx.store_raw(
        connector.cfg.id, response.content, "application/json", ".json"
    )
    if response.status_code == 204 or not response.content.strip():
        return None, raw_ref, sha
    content_type = response.headers.get("content-type", "")
    if "json" not in content_type and not response.content.lstrip().startswith((b"{", b"[")):
        raise ValueError(f"non-JSON response: {response.text[:200]!r}")
    return response.json(), raw_ref, sha

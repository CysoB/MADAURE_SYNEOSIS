"""Bronze layer: raw bytes are content-addressed and never overwritten."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from synoesis.core.storage import ObjectStore


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bronze_key(source_id: str, sha256: str, when: datetime, ext: str = "") -> str:
    day = when.astimezone(UTC).strftime("%Y-%m-%d")
    return f"bronze/{source_id}/{day}/{sha256}{ext}"


def store_raw(
    store: ObjectStore,
    source_id: str,
    data: bytes,
    content_type: str,
    ext: str = "",
    when: datetime | None = None,
) -> tuple[str, str]:
    """Store raw bytes and return (key, sha256)."""
    digest = sha256_hex(data)
    key = bronze_key(source_id, digest, when or datetime.now(UTC), ext)
    store.put(key, data, content_type)
    return key, digest

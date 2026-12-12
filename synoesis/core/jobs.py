"""Tiny Redis job queue between the API and the worker (ingest runs, manual uploads).
The API never runs ingestion itself."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import redis

QUEUE = "synoesis:jobs"
JOB_TTL_S = 7 * 24 * 3600


def get_redis(url: str) -> redis.Redis:
    return redis.Redis.from_url(url, decode_responses=True)


def enqueue_job(client: redis.Redis, kind: str, payload: dict[str, Any]) -> str:
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "kind": kind,
        "payload": payload,
        "queued_at": datetime.now(UTC).isoformat(),
    }
    set_status(client, job_id, "queued")
    client.rpush(QUEUE, json.dumps(job))
    return job_id


def set_status(client: redis.Redis, job_id: str, status: str, detail: str | None = None) -> None:
    key = f"synoesis:job:{job_id}"
    client.hset(
        key,
        mapping={
            "status": status,
            "detail": detail or "",
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )
    client.expire(key, JOB_TTL_S)


def get_status(client: redis.Redis, job_id: str) -> dict[str, str]:
    return client.hgetall(f"synoesis:job:{job_id}")  # type: ignore[return-value]


def pop_job(client: redis.Redis, timeout_s: int = 5) -> dict[str, Any] | None:
    item = client.blpop([QUEUE], timeout=timeout_s)
    return json.loads(item[1]) if item else None

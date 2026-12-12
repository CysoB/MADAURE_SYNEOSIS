from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Response
from sqlalchemy import text

from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.jobs import get_redis

router = APIRouter(tags=["health"])


def _check(fn: Any) -> str:
    try:
        fn()
    except Exception as exc:
        return f"error: {type(exc).__name__}"
    return "ok"


@router.get("/health")
def health(response: Response) -> dict[str, Any]:
    settings = get_settings()

    def postgres() -> None:
        with session_scope(readonly=True) as session:
            session.execute(text("SELECT 1"))

    def weaviate() -> None:
        url = f"http://{settings.weaviate_host}:{settings.weaviate_http_port}/v1/.well-known/ready"
        httpx.get(url, timeout=3).raise_for_status()

    def minio() -> None:
        scheme = "https" if settings.minio_secure else "http"
        httpx.get(
            f"{scheme}://{settings.minio_endpoint}/minio/health/live", timeout=3
        ).raise_for_status()

    components = {
        "postgres": _check(postgres),
        "redis": _check(lambda: get_redis(settings.redis_url).ping()),
        "weaviate": _check(weaviate),
        "minio": _check(minio),
    }
    ok = components["postgres"] == "ok"
    response.status_code = 200 if ok else 503
    return {
        "status": "ok" if all(v == "ok" for v in components.values()) else "degraded",
        "components": components,
    }

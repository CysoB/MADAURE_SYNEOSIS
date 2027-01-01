from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Query, Response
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


@router.get("/health/state")
def system_state() -> dict[str, Any]:
    """Services, connectors, queues, quota, memory, disk, backups, and what needs attention."""
    from synoesis.flow.settings import current
    from synoesis.system import problems, state

    found = state(get_settings(), api=False)
    found["services"]["api"] = "ok"
    found["flow"] = {"collect": current().collect, "analyse": current().analyse}
    return {**found, "problems": [sentence for _, _, sentence in problems(found)]}


@router.get("/health/availability")
def system_availability(hours: float = Query(24, gt=0, le=720)) -> dict[str, Any]:
    """Share of the time each program was beating, and its restarts with their cause."""
    from synoesis.core.heartbeat import availability

    return availability(hours)


@router.get("/health/freshness")
def data_freshness(hours: int = Query(24, ge=1, le=720)) -> dict[str, Any]:
    """Delays by family of sources and by step, against their target, and what changed."""
    from synoesis.freshness import freshness

    return freshness(get_settings(), hours)


@router.get("/health/routes")
def answer_routes(days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
    """Cost and quality of each way of answering, and what the cache saved."""
    from synoesis.api.answers import answer_cache
    from synoesis.freshness import route_costs

    try:
        cache = answer_cache().metrics()
    except Exception:
        cache = {}
    return {"days": days, "routes": route_costs(days), "cache": cache}


@router.get("/health/journal")
def system_journal(hours: float = Query(24, gt=0, le=720)) -> list[dict[str, Any]]:
    """The samples of the worker, thinned out to a few hundred points."""
    from synoesis.system import read_journal

    return [
        {
            "at": r["at"], "memory_mb": r["memory"].get("total_mb"),
            "available_mb": r["memory"].get("available_mb"), "search_ms": r.get("search_ms"),
            "failed_runs": r.get("failed_runs"), "runs": r.get("runs"),
            "documents": r.get("documents"), "llm_queue": sum(r["queues"].get("llm", {}).values()),
            "disk_free_gb": r["disk"].get("free_gb"),
            "reserved_mb": r["memory"].get("reserved_mb"),
            "backlog": (r.get("flow") or {}).get("waiting"),
        }
        for r in read_journal(hours)
    ]  # fmt: skip

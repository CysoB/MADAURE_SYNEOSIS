"""FastAPI application."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from prometheus_client import make_asgi_app
from starlette.middleware.trustedhost import TrustedHostMiddleware

from synoesis.api.limits import LimitsMiddleware
from synoesis.api.routes import (
    admin,
    alerts,
    analysis,
    analytics,
    annotation,
    ask,
    briefs,
    countries,
    coverage,
    dashboard,
    documents,
    entities,
    events,
    flow,
    forecasts,
    health,
    hypergraph,
    investigations,
    novelty,
    reading,
    scenarios,
    search,
    signals,
    sources,
    stream,
    watchlists,
)
from synoesis.core import heartbeat
from synoesis.core.config import get_settings
from synoesis.core.logging import setup_logging
from synoesis.core.metrics import HTTP_LATENCY
from synoesis.core.telemetry import setup_telemetry


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    setup_telemetry("synoesis-api", settings)
    if settings.env != "test":
        import threading

        def warm() -> None:
            try:
                from synoesis.api.deps import get_qa_service
                from synoesis.models.client import ensure_service

                ensure_service()

                get_qa_service().agent.retriever.embedder.embed(["synoesis"])
            except Exception:
                return

        from synoesis.agents.t2.service import dispatcher

        threading.Thread(target=warm, daemon=True, name="embedder-warm").start()
        stop = threading.Event()
        threading.Thread(target=dispatcher, args=(stop,), daemon=True, name="t2-queue").start()
        beat = heartbeat.start("api")
        yield
        beat.set()
        stop.set()
        return
    yield


def _operation_id(route: APIRoute) -> str:
    # Stable, readable names in the generated TypeScript client.
    return route.name


app = FastAPI(
    title="MADAURE SYNOESIS",
    version="0.8.0",
    lifespan=lifespan,
    generate_unique_id_function=_operation_id,
)
app.add_middleware(
    LimitsMiddleware,
    per_minute=get_settings().api_per_minute,
    costly_per_minute=get_settings().api_costly_per_minute,
    max_body=get_settings().api_max_body,
)
# A page elsewhere that points its own name at this machine is refused (DNS rebinding).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=get_settings().allowed_hosts)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def latency(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.monotonic()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    HTTP_LATENCY.labels(request.method, path, str(response.status_code)).observe(
        time.monotonic() - started
    )
    return response


for module in (
    health,
    hypergraph,
    sources,
    flow,
    documents,
    ask,
    events,
    entities,
    analytics,
    dashboard,
    stream,
    admin,
    investigations,
    novelty,
    reading,
    analysis,
    forecasts,
    scenarios,
    search,
    watchlists,
    alerts,
    signals,
    briefs,
    countries,
    coverage,
    annotation,
):
    app.include_router(module.router)
app.mount("/metrics", make_asgi_app())

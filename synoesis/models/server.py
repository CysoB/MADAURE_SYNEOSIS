"""Model service: `python -m synoesis.models.server`. Listens on this machine only."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from synoesis.core import heartbeat
from synoesis.core.config import get_settings
from synoesis.models.engine import ModelHouse

log = logging.getLogger(__name__)
settings = get_settings()
house = ModelHouse(
    settings.model_threads, settings.model_service_max_mb, settings.model_service_idle_s
)


def follow_settings() -> None:
    """Models that the budget can hold stay loaded: loading one costs seconds each time."""
    from synoesis.flow.capacity import budget
    from synoesis.flow.settings import current

    flow = current()
    room = min(4000, int(budget(flow).mb * 0.7))
    house.follow(min(flow.cores, 8), max(settings.model_service_max_mb, room), flow.gpu)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    stop = threading.Event()

    def sweep() -> None:
        while not stop.wait(20):
            try:
                follow_settings()
            except Exception as exc:
                log.warning("settings not applied: %s", type(exc).__name__)
            house.sweep()

    threading.Thread(target=sweep, daemon=True, name="idle-models").start()
    beat = heartbeat.start("models")
    yield
    beat.set()
    stop.set()


app = FastAPI(title="SYNOESIS models", lifespan=lifespan, docs_url=None, openapi_url=None)


class Texts(BaseModel):
    texts: list[str] = Field(max_length=512)


class Rerank(Texts):
    query: str
    length: int = Field(192, ge=16, le=512)


class Pairs(BaseModel):
    pairs: list[tuple[str, str]] = Field(max_length=512)


class Ner(Texts):
    labels: list[str]
    threshold: float = Field(0.5, gt=0, lt=1)


@app.exception_handler(Exception)
def short_of_memory(_: Request, exc: Exception) -> JSONResponse:
    """The machine has no memory left: give back what is held, and say so. It is not the fault
    of the text, which must not be counted as unreadable."""
    if isinstance(exc, MemoryError) or "bad allocation" in str(exc):
        house.free()
        return JSONResponse({"detail": "mémoire"}, 503)
    return JSONResponse({"detail": type(exc).__name__}, 500)


@app.get("/state")
def state() -> dict[str, Any]:
    return house.state()


@app.post("/free")
def free() -> dict[str, Any]:
    """Every model given back: the calibration measures each one from there."""
    house.free()
    return house.state()


@app.post("/embed")
def embed(body: Texts) -> list[list[float]]:
    return house.embed(body.texts)


@app.post("/rerank")
def rerank(body: Rerank) -> list[float]:
    return house.rerank(body.query, body.texts, body.length)


@app.post("/nli")
def nli(body: Pairs) -> list[dict[str, float]]:
    return house.nli(body.pairs)


@app.post("/guard")
def guard(body: Texts) -> list[float]:
    return house.guard(body.texts)


@app.post("/ner")
def ner(body: Ner) -> list[list[Any]]:
    return house.ner(body.texts, body.labels, body.threshold)


def main() -> None:
    import uvicorn

    host, port = settings.model_service_host, settings.model_service_port
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()

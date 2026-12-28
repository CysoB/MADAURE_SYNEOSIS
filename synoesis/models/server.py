"""Model service: `python -m synoesis.models.server`. Listens on this machine only."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from synoesis.core import heartbeat
from synoesis.core.config import get_settings
from synoesis.models.engine import ModelHouse

settings = get_settings()
house = ModelHouse(
    settings.model_threads, settings.model_service_max_mb, settings.model_service_idle_s
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    stop = threading.Event()

    def sweep() -> None:
        while not stop.wait(20):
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


@app.get("/state")
def state() -> dict[str, Any]:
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

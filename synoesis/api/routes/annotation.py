"""Annotation queues: a person confirms or corrects the labels of the bench."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from synoesis.core.db import session_scope
from synoesis.eval import annotation as queues

router = APIRouter(prefix="/annotation", tags=["annotation"])


class QueueOut(BaseModel):
    name: str
    title: str
    question: str
    total: int
    validated: int
    test: int
    test_validated: int
    frozen: str | None = Field(description="intact, altered, or null without a test set")
    languages: dict[str, dict[str, int]]


class OptionOut(BaseModel):
    value: str
    label: str
    key: str


class FieldOut(BaseModel):
    label: str
    text: str


class ItemOut(BaseModel):
    id: str
    language: str
    split: str
    uncertainty: float | None
    fields: list[FieldOut]
    proposal: str | None
    options: list[OptionOut]


class AnswerIn(BaseModel):
    value: str = Field(min_length=1, max_length=64)
    annotator: str = Field(default="analyste", min_length=1, max_length=64)


class AnnotationOut(BaseModel):
    id: uuid.UUID
    queue: str
    item_id: str
    value: str


def _known(name: str) -> queues.Queue:
    if name not in queues.QUEUES:
        raise HTTPException(404, "unknown queue")
    return queues.QUEUES[name]


def _out(row: Any) -> AnnotationOut:
    value = row.answer[queues.QUEUES[row.queue].field]
    return AnnotationOut(id=row.id, queue=row.queue, item_id=row.item_id, value=value)


@router.get("/queues")
def list_queues() -> list[QueueOut]:
    return [QueueOut(**row) for row in queues.counters()]


@router.get("/queues/{name}")
def queue_items(
    name: str,
    language: str | None = Query(None, max_length=8),
    limit: int = Query(20, ge=1, le=100),
) -> list[ItemOut]:
    _known(name)
    return [ItemOut(**row) for row in queues.pending(name, language, limit)]


@router.post("/queues/{name}/{item_id}")
def answer_item(name: str, item_id: str, body: AnswerIn) -> AnnotationOut:
    _known(name)
    with session_scope() as session:
        try:
            return _out(queues.answer(session, name, item_id, body.value, body.annotator))
        except KeyError as exc:
            raise HTTPException(404, "unknown item") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/undo")
def undo_answer(annotator: str = Query("analyste", max_length=64)) -> AnnotationOut:
    with session_scope() as session:
        row = queues.undo_last(session, annotator)
        if row is None:
            raise HTTPException(404, "nothing to undo")
        return _out(row)

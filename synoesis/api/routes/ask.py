from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from synoesis.agents.schemas import AskContext, QAResponse
from synoesis.api.answers import Asked
from synoesis.api.audit import record_answer
from synoesis.api.deps import get_qa_service
from synoesis.api.qa_session import STORE, close_turn, open_turn
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, QATrace

router = APIRouter(tags=["qa"])


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    include_probation: bool = False
    context: AskContext | None = None
    regenerate: bool = False
    session_id: str | None = Field(default=None, max_length=64)
    user_id: str = Field(default="local", max_length=64)


def persist_trace(question: str, response: QAResponse, details: dict[str, Any]) -> None:
    record_answer(question, response, cached=response.cache is not None)
    # Persistence is done here, by the API: the agents only hold a read-only database role.
    with session_scope() as session:
        session.add(
            QATrace(
                question=question,
                tier=response.tier.value,
                intent=response.intent.value if response.intent else "none",
                response=response.model_dump(mode="json"),
                chunk_ids=[s.chunk_id for s in response.sources],
                abstained=response.abstained,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                latency_ms=response.latency_ms or 0,
                trace_id=response.trace_id,
            )
        )
        session.add(
            AuditLog(
                actor="api",
                action="qa.ask",
                target=response.tier.value,
                details={"sources": len(response.sources), **details},
                trace_id=response.trace_id,
            )
        )


@router.post("/ask")
def ask(request: AskRequest) -> QAResponse:
    context, early, resolution = open_turn(
        request.question, request.context, request.session_id, request.user_id
    )
    if early is not None:
        return early
    asked = Asked(request.question, request.include_probation, context)
    kept = None if request.regenerate else asked.lookup()
    if kept is not None:
        response = QAResponse.model_validate(kept)
    else:
        response = get_qa_service().ask(
            request.question, include_probation=request.include_probation, context=context
        )
        asked.store(response.model_dump(mode="json"))
    close_turn(request.question, response, request.session_id, request.user_id, resolution)
    persist_trace(request.question, response, {"include_probation": request.include_probation})
    return response


class SessionReset(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    user_id: str = Field(default="local", max_length=64)


@router.post("/ask/session/reset")
def reset_session(request: SessionReset) -> dict[str, str]:
    STORE.reset(request.user_id, request.session_id)
    return {"status": "reset"}

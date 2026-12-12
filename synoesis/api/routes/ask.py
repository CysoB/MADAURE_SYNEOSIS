from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from synoesis.agents.schemas import AskContext, QAResponse
from synoesis.api.deps import get_qa_service
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, QATrace

router = APIRouter(tags=["qa"])


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    include_probation: bool = False
    context: AskContext | None = None


def persist_trace(question: str, response: QAResponse, details: dict[str, Any]) -> None:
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
    response = get_qa_service().ask(
        request.question, include_probation=request.include_probation, context=request.context
    )
    persist_trace(request.question, response, {"include_probation": request.include_probation})
    return response

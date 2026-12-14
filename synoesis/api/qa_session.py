"""Binds one QA request to the process-local conversation memory."""

from __future__ import annotations

from synoesis.agents.schemas import AskContext, QAResponse, Tier
from synoesis.agents.session_memory import Resolution, SessionStore

STORE = SessionStore()


def open_turn(
    question: str,
    context: AskContext | None,
    session_id: str | None,
    user_id: str,
    stamp: str = "",
) -> tuple[AskContext | None, QAResponse | None, Resolution | None]:
    if not session_id:
        return context, None, None
    current = context or AskContext()
    resolution = STORE.resolve(
        user_id=user_id,
        session_id=session_id,
        question=question,
        countries=list(current.countries),
        date_from=current.date_from,
        date_to=current.date_to,
        stamp=stamp,
    )
    if resolution.clarify:
        return current, _clarify(question, resolution.clarify), resolution
    merged = current.model_copy(
        update={
            "countries": resolution.countries,
            "date_from": resolution.date_from,
            "date_to": resolution.date_to,
            "focus": resolution.focus,
        }
    )
    return merged, None, resolution


def close_turn(
    question: str,
    response: QAResponse,
    session_id: str | None,
    user_id: str,
    resolution: Resolution | None,
    stamp: str = "",
) -> None:
    if not session_id or resolution is None or resolution.relation == "clarify":
        return
    filters = response.filters or {}
    countries = [str(item).upper() for item in (filters.get("countries") or resolution.countries)]
    entities = [response.events[0].title] if response.events else []
    excerpt = "" if response.abstained else response.answer
    STORE.record(
        user_id=user_id,
        session_id=session_id,
        question=question,
        countries=countries,
        date_from=resolution.date_from,
        date_to=resolution.date_to,
        entities=entities[:4],
        excerpt=excerpt,
        stamp=stamp,
    )


def _clarify(question: str, reason: str) -> QAResponse:
    return QAResponse(
        question=question,
        tier=Tier.REJECTED,
        answer="",
        abstained=True,
        abstention_reason=reason,
    )

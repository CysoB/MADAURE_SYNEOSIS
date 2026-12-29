"""LLM usage accounting: one row per call in `llm_usage` (tokens, latency, TTFT, 429s), and
the global daily token budget that batch extraction must respect."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.core.models import LLMUsage

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class UsageRecord:
    provider: str
    model: str
    purpose: str
    input_tokens: int
    output_tokens: int
    latency_ms: float | None
    status: str  # ok | rate_limited | error
    ttft_ms: float | None = None
    cached_tokens: int = 0
    error: str | None = None


UsageRecorder = Callable[[UsageRecord], None]


def is_rate_limit(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )
    return status == 429 or type(exc).__name__ == "RateLimitError"


def sql_recorder() -> UsageRecorder:
    """Writes each record in its own short transaction (never inside the caller's)."""
    from synoesis.core.db import session_scope

    def record(r: UsageRecord) -> None:
        try:
            with session_scope() as session:
                session.add(
                    LLMUsage(
                        provider=r.provider,
                        model=r.model,
                        purpose=r.purpose,
                        input_tokens=r.input_tokens,
                        output_tokens=r.output_tokens,
                        latency_ms=r.latency_ms,
                        ttft_ms=r.ttft_ms,
                        cached_tokens=r.cached_tokens,
                        status=r.status,
                        error=(r.error or "")[:500] or None,
                    )
                )
        except Exception as exc:  # accounting must never break a request
            log.warning("could not record LLM usage: %s", exc)

    return record


def tokens_used_today(session: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = session.scalar(
        select(func.coalesce(func.sum(LLMUsage.input_tokens + LLMUsage.output_tokens), 0)).where(
            LLMUsage.at >= start
        )
    )
    return int(total or 0)


def daily_tokens_left(session: Session, daily_budget: int) -> int:
    return max(0, daily_budget - tokens_used_today(session))

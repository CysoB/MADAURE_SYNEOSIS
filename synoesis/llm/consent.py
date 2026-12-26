"""What may leave for the free backup services. Public content (articles, claims read in them)
always may. The words of the analyst (questions, notes, investigations, watchlists) only after an
explicit yes in Administration; off by default. The answer is kept in the audit log."""

from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog

ACTION = "llm.consent"
# Tasks fed by collected articles only. Any other name, known or new, counts as private.
PUBLIC = frozenset({"claims", "classify", "translate", "narrative"})
_CACHE_S = 30.0
_cache: tuple[float, bool] | None = None


def allow(session: Session, allowed: bool) -> None:
    global _cache
    session.add(
        AuditLog(actor="analyst", action=ACTION, target="backups", details={"allowed": allowed})
    )
    _cache = None


def allowed() -> bool:
    global _cache
    if _cache is None or time.monotonic() - _cache[0] > _CACHE_S:
        with session_scope(readonly=True) as session:
            found = session.scalar(
                select(AuditLog.details)
                .where(AuditLog.action == ACTION)
                .order_by(AuditLog.at.desc())
                .limit(1)
            )
        _cache = (time.monotonic(), bool(found and found.get("allowed")))
    return _cache[1]


def may_leave(purpose: str) -> bool:
    return purpose in PUBLIC or allowed()

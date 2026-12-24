"""Brief of the day: always served from the stored copy. Only the scheduled task and the
analyst's explicit request rebuild it; opening an old brief shows it with its date."""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter

from synoesis.api.audit import record
from synoesis.api.deps import get_qa_service, light_verifier
from synoesis.briefs.daily import BriefOut, latest, regenerate
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope

router = APIRouter(prefix="/briefs", tags=["briefs"])
log = logging.getLogger(__name__)
_refresh = threading.Lock()


def refresh() -> None:
    try:
        brief = regenerate(get_settings(), get_qa_service().agent.provider, light_verifier())
        if brief is not None:
            record(
                "brief du jour",
                {"tier": "brief"},
                {"facts": [f.sentence for f in brief.facts], "removed": brief.removed},
                [c.chunk_id for f in brief.facts for c in f.citations],
                [{"claim": f.sentence, "verdict": f.verdict} for f in brief.facts],
            )
    except Exception:
        log.exception("daily brief failed")
    finally:
        _refresh.release()


def _start_refresh() -> bool:
    if not _refresh.acquire(blocking=False):
        return False
    threading.Thread(target=refresh, daemon=True, name="daily-brief").start()
    return True


@router.get("/daily")
def daily_brief() -> BriefOut:
    with session_scope(readonly=True) as session:
        brief = latest(session, get_settings())
    return brief or BriefOut(status="empty", note="Aucun brief n'a encore été produit.")


@router.post("/daily/refresh", status_code=202)
def refresh_brief() -> dict[str, bool]:
    return {"started": _start_refresh()}

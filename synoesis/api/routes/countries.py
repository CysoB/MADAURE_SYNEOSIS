"""Country profiles, and exports of any deliverable as DOCX or PDF."""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import Response

from synoesis.analysis.country import CountryProfile, CountrySummary, build_profile, summaries
from synoesis.api.deps import light_verifier
from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog
from synoesis.export import build
from synoesis.export.document import MEDIA, Format, render

router = APIRouter(tags=["countries"])
Kind = Literal["investigation", "brief", "watchlist", "country"]


@router.get("/countries")
def list_countries() -> list[CountrySummary]:
    with session_scope(readonly=True) as session:
        return summaries(session)


@router.get("/countries/{code}")
def country_profile(code: str = Path(pattern="^[A-Za-z]{2}$")) -> CountryProfile:
    with session_scope(readonly=True) as session:
        return build_profile(session, code)


@router.get("/exports/{kind}/{ref}", response_class=Response)
def export(
    kind: Kind,
    ref: str,
    format: Format = Query("pdf"),
    version: int | None = Query(None, ge=1, description="Version of a living brief"),
) -> Response:
    try:
        with session_scope(readonly=True) as session:
            if kind == "investigation":
                report = build.investigation_report(session, uuid.UUID(ref), light_verifier)
            elif kind == "brief":
                report = build.brief_report(session, ref)
            elif kind == "watchlist":
                report = build.watchlist_report(session, uuid.UUID(ref), version)
            elif re.fullmatch("[A-Za-z]{2}", ref):
                report = build.country_report(session, ref)
            else:
                raise ValueError(ref)
    except build.NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "invalid reference") from exc
    content = render(report, format)
    if len(content) > get_settings().export_max_bytes:
        raise HTTPException(413, "export trop volumineux")
    with session_scope() as session:
        session.add(
            AuditLog(
                actor="analyst",
                action="export",
                target=f"{kind}:{ref}",
                details={"format": format, "references": len(report.references)},
            )
        )
    plain = unicodedata.normalize("NFKD", report.title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:60] or kind
    name = f"synoesis-{slug}-{datetime.now(UTC):%Y%m%d}.{format}"
    return Response(
        content,
        media_type=MEDIA[format],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )

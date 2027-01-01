"""The « Ingestion et analyse » screen: settings, estimate, calibration, sources, health."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select

from synoesis.core.config import get_settings
from synoesis.core.db import session_scope
from synoesis.core.models import AuditLog, Document, FlowSetting, Source, SourceProposal
from synoesis.flow import calibrate, capacity, manage
from synoesis.flow import settings as flow
from synoesis.flow.discover import discover
from synoesis.flow.health import health
from synoesis.flow.machine import detect
from synoesis.flow.settings import FlowSettings, changed, with_profile
from synoesis.flow.sources import METADATA, REGIONS, control_of, sheet_minutes
from synoesis.ingest.core.admin import SourceExistsError, add_sources
from synoesis.ingest.core.health import upsert_source
from synoesis.ingest.core.registry import RegistryError

router = APIRouter(prefix="/flow", tags=["flow"])
ACTOR = "analyst"
FORMAT = "synoesis-flow"


class Machine(BaseModel):
    """What this computer is. `suggested` comes with the last calibration."""

    model_config = ConfigDict(extra="allow")
    memory_mb: int
    available_mb: int | None = None
    docker_memory_mb: int | None = None
    cores: int
    system: str | None = None
    gpu: dict[str, Any] | None = None
    disk_free_gb: float | None = None


class CalibrationOut(BaseModel):
    at: datetime
    seconds: float
    steps: dict[str, dict[str, Any]]
    suggested: str | None
    base_mb: int | None


class SettingChange(BaseModel):
    at: datetime
    actor: str
    changes: dict[str, Any]


class FlowOut(BaseModel):
    settings: FlowSettings
    defaults: FlowSettings
    profiles: dict[str, dict[str, Any]]
    regions: list[str]
    machine: Machine
    calibration: CalibrationOut | None
    history: list[SettingChange]
    worker: bool


class Estimate(BaseModel):
    incoming_per_hour: int
    to_analyse_per_hour: int
    analysis_per_hour: int | None
    analysis_time_share: float | None = None
    margin_per_hour: int | None
    waiting: int
    hours_to_clear: float | None
    freshness: list[dict[str, Any]]
    memory_mb: int | None
    memory_budget_mb: int
    warnings: list[str]
    calibrated_at: str | None
    sources: int
    changes: dict[str, Any] = {}


def _checked(values: dict[str, Any]) -> FlowSettings:
    """The values given, over those in force."""
    with session_scope(readonly=True) as session:
        now = flow.load(session).model_dump()
    try:
        return FlowSettings.model_validate(_merged(now, values))
    except ValidationError as exc:
        first = exc.errors()[0]
        place = ".".join(str(p) for p in first["loc"])
        raise HTTPException(422, f"{place} : {first['msg']}".removeprefix(" : ")) from exc


def _merged(now: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    out = dict(now)
    for key, value in new.items():
        known = out.get(key)
        out[key] = (
            _merged(known, value) if isinstance(known, dict) and isinstance(value, dict) else value
        )
    return out


@router.get("")
def read() -> FlowOut:
    from synoesis.flow.engine import read_state

    with session_scope(readonly=True) as session:
        found = flow.load(session)
        row = capacity.last_calibration(session)
        history = session.scalars(select(FlowSetting).order_by(FlowSetting.id.desc()).limit(30))
        return FlowOut(
            settings=found, defaults=FlowSettings(), profiles=flow.PROFILES,
            regions=list(REGIONS), machine=Machine(**_machine()),
            calibration=CalibrationOut(
                at=row.at, seconds=row.seconds, steps=row.steps,
                suggested=row.machine.get("suggested"), base_mb=row.machine.get("base_mb"),
            ) if row else None,
            history=[SettingChange(at=h.at, actor=h.actor, changes=h.changes) for h in history],
            worker=read_state() is not None,
        )  # fmt: skip


_seen: dict[str, Any] = {}


def _machine() -> dict[str, Any]:
    """Asking Docker and the graphics card takes a second: kept for ten minutes."""
    if not _seen or datetime.now(UTC) - _seen["at"] > timedelta(minutes=10):
        _seen.update(at=datetime.now(UTC), machine=detect())
    return dict(_seen["machine"])


@router.post("/estimate")
def estimate(values: dict[str, Any]) -> Estimate:
    """Effect of these settings, without applying them."""
    wanted = _checked(values)
    with session_scope(readonly=True) as session:
        found = capacity.forecast(session, wanted, datetime.now())
        before = flow.load(session).model_dump(mode="json")
    return Estimate(**found, changes=changed(before, wanted.model_dump(mode="json")))


class ProfileChoice(BaseModel):
    profile: flow.Profile


@router.post("/profile")
def profile(choice: ProfileChoice) -> FlowSettings:
    """The settings this profile would give on this machine. Nothing is saved."""
    with session_scope(readonly=True) as session:
        return with_profile(flow.load(session), choice.profile, _machine())


@router.patch("")
def save(values: dict[str, Any]) -> dict[str, Any]:
    """Applied within seconds, kept with who, when and the old value."""
    wanted = _checked(values)
    with session_scope() as session:
        return {"changes": flow.save(session, wanted, ACTOR)}


class FlowFile(BaseModel):
    """File of settings, to carry a configuration to another computer."""

    format: Literal["synoesis-flow"]
    version: Literal[1]
    settings: dict[str, Any]
    exported_at: datetime | None = None


@router.get("/export")
def export_settings() -> FlowFile:
    with session_scope(readonly=True) as session:
        values = flow.load(session).model_dump(mode="json")
    return FlowFile(format=FORMAT, version=1, settings=values, exported_at=datetime.now(UTC))


@router.post("/import")
def read_file(file: FlowFile) -> FlowSettings:
    """Checks a file and gives its settings, to be looked at before they are applied. The two
    switches stay as they are here: a file never starts a collection."""
    values = {k: v for k, v in file.settings.items() if k not in ("collect", "analyse")}
    return _checked(values)


# --- calibration --------------------------------------------------------------------------------


@router.post("/calibrate", status_code=202)
def start_calibration() -> dict[str, Any]:
    found = calibrate.progress()
    if found and found["step"] not in ("terminée", "échec"):
        since = datetime.now(UTC) - datetime.fromisoformat(found["at"])
        if since < timedelta(minutes=10):
            raise HTTPException(409, "calibration déjà en cours")
    calibrate._tell("attente", 0, 4)
    subprocess.Popen(
        [sys.executable, "-m", "synoesis.flow.calibrate"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )  # fmt: skip
    return {"step": "attente"}


@router.get("/calibration")
def calibration_progress() -> dict[str, Any]:
    return calibrate.progress() or {"step": "aucune"}


@router.get("/health")
def flow_health() -> dict[str, Any]:
    """Stages, queues, shares, waits, and the most useful setting when the backlog grows."""
    with session_scope(readonly=True) as session:
        return health(session, flow.load(session))


# --- sources ------------------------------------------------------------------------------------


class SourceControl(BaseModel):
    id: str
    name: str
    language: str | None
    country: str | None
    family: str | None
    status: str
    priority: str
    interval_min: int | None
    max_per_run: int | None
    mode: str
    sheet_minutes: int
    minutes: int | None  # real rhythm now; null when it does not run
    per_day: float
    held: int
    failure_kind: str | None
    failures: int
    left: int
    gap: bool


@router.get("/sources")
def source_controls() -> list[SourceControl]:
    with session_scope(readonly=True) as session:
        found = flow.load(session)
        rates = {r["id"]: r for r in capacity.rhythm(session, found)}
        usual = capacity.usual_yield(session)
        held = dict(
            session.execute(
                select(Document.source_id, func.count())
                .where(Document.hold == METADATA)
                .group_by(Document.source_id)
            ).all()
        )
        out = []
        for row in session.scalars(select(Source).order_by(Source.name)):
            control, state = control_of(row), row.fetch_state or {}
            try:
                sheet = sheet_minutes(row.schedule)
            except ValueError:
                sheet = 0
            out.append(
                SourceControl(
                    id=row.id, name=row.name, language=row.language, country=row.country,
                    family=row.source_kind, status=row.status, **control.model_dump(),
                    sheet_minutes=sheet, minutes=(rates.get(row.id) or {}).get("minutes"),
                    per_day=round(24 * usual.get(row.id, 0.0), 1), held=held.get(row.id, 0),
                    failure_kind=state.get("failure_kind"), failures=int(state.get("failures", 0)),
                    left=int(state.get("left") or 0), gap=bool(state.get("gap")),
                )
            )  # fmt: skip
        return out


class SourcesChange(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    control: dict[str, Any] = {}
    status: Literal["paused", "retired", "resume"] | None = None


@router.patch("/sources")
def change_sources(request: SourcesChange) -> list[str]:
    """One or many sources at once. Removed: no longer visited, its articles stay."""
    try:
        with session_scope() as session:
            return manage.change(session, request.ids, request.control, request.status, ACTOR)
    except KeyError as exc:
        raise HTTPException(404, f"source inconnue : {exc.args[0]}") from exc
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"]) from exc


@router.post("/sources/{source_id}/release")
def release_source(source_id: str) -> dict[str, int]:
    """Analyse the articles kept as metadata only."""
    with session_scope() as session:
        if session.get(Source, source_id) is None:
            raise HTTPException(404, f"source inconnue : {source_id}")
        count = manage.release(session, source_id)
        session.add(
            AuditLog(
                actor=ACTOR, action="source.release", target=source_id, details={"count": count}
            )
        )
        return {"released": count}


class DiscoverRequest(BaseModel):
    url: str = Field(min_length=4, max_length=500)


class Discovered(BaseModel):
    ok: bool
    refused: bool
    reason: str
    steps: list[dict[str, Any]]
    feed: dict[str, Any] | None = None
    entry: dict[str, Any] | None = None


@router.post("/discover")
def discover_source(request: DiscoverRequest) -> Discovered:
    """Looks for the feed of a site. Nothing is recorded; a refusal is never worked around."""
    with session_scope(readonly=True) as session:
        rows = session.execute(select(Source.id, Source.config["url"].astext))
        known = {(url or f"id:{i}").rstrip("/"): i for i, url in rows}
    return Discovered(**discover(request.url, get_settings(), known))


@router.post("/sources", status_code=201)
def confirm_source(entry: dict[str, Any]) -> dict[str, Any]:
    """The sheet the user has read and corrected. The source enters in probation."""
    try:
        ((cfg, status),) = add_sources([entry], get_settings())
    except SourceExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except RegistryError as exc:
        raise HTTPException(422, str(exc)) from exc
    with session_scope() as session:
        upsert_source(session, cfg, actor=ACTOR)
    return {"id": cfg.id, "health_ok": status.ok, "health_detail": status.detail}


class ProposalOut(BaseModel):
    id: str
    kind: str
    title: str
    reason: str
    status: str
    entry: dict[str, Any]


class Offers(BaseModel):
    proposals: list[ProposalOut]
    suggestions: list[dict[str, Any]]


@router.get("/offers")
def offers(everything: bool = Query(False)) -> Offers:
    """Sources proposed and changes suggested. Nothing here is applied by itself."""
    with session_scope() as session:
        manage.ensure_proposals(session)
        session.flush()
        query = select(SourceProposal).order_by(SourceProposal.kind, SourceProposal.title)
        if not everything:
            query = query.where(SourceProposal.status == "proposed")
        return Offers(
            proposals=[
                ProposalOut(
                    id=p.id, kind=p.kind, title=p.title, reason=p.reason, status=p.status,
                    entry=p.payload.get("entry") or {},
                )
                for p in session.scalars(query)
            ],
            suggestions=manage.suggestions(session),
        )  # fmt: skip


class ProposalDecision(BaseModel):
    accept: bool


@router.post("/proposals/{proposal_id}")
def decide(proposal_id: str, decision: ProposalDecision) -> dict[str, Any]:
    try:
        with session_scope() as session:
            return manage.decide(session, get_settings(), proposal_id, decision.accept)
    except KeyError as exc:
        raise HTTPException(404, "proposition inconnue") from exc
    except (SourceExistsError, RegistryError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc

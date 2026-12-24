"""Source health checks, and registry <-> database synchronization."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from synoesis.core.config import Settings
from synoesis.core.models import AuditLog, Source
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.core.models import HealthStatus, SourceConfig, SourceStatus
from synoesis.ingest.core.registry import build_connector

SHEET_COLUMNS = (
    "connector_type",
    "endpoint",
    "terms_url",
    "quota_value",
    "quota_period",
    "auth_type",
    "secret_ref",
    "rights_policy",
    "source_kind",
)


def check_source(cfg: SourceConfig, settings: Settings) -> HealthStatus:
    """Dry-run health check: raw data goes to a throwaway in-memory store."""
    ctx = build_context(settings, MemoryObjectStore())
    try:
        return build_connector(cfg, ctx).healthcheck()
    finally:
        ctx.http.close()


def upsert_source(session: Session, cfg: SourceConfig, actor: str = "registry") -> Source:
    """Insert a registry entry, or refresh its configuration. The status of an existing
    source is never changed by the registry: activation is a human decision."""
    config = cfg.model_dump(mode="json", exclude={"status"})
    row = session.get(Source, cfg.id)
    if row is None:
        row = Source(id=cfg.id, status=cfg.status.value, fetch_state={})
        session.add(row)
        session.add(
            AuditLog(actor=actor, action="source.add", target=cfg.id, details={"kind": cfg.kind})
        )
    row.name, row.kind, row.config = cfg.display_name, cfg.kind, config
    row.language, row.categories = cfg.language, cfg.categories
    if "country" not in (row.profile or {}):  # an analyst's correction outlives the registry
        row.country = cfg.country
    row.reliability, row.fulltext, row.schedule = cfg.reliability, cfg.fulltext, cfg.schedule
    row.license, row.commercial_use = cfg.license, cfg.commercial_use
    for name in SHEET_COLUMNS:
        setattr(row, name, getattr(cfg, name))
    return row


def set_status(session: Session, source_id: str, status: SourceStatus, actor: str) -> None:
    row = session.get(Source, source_id)
    if row is None:
        raise KeyError(source_id)
    session.add(
        AuditLog(
            actor=actor,
            action="source.status",
            target=source_id,
            details={"from": row.status, "to": status.value},
        )
    )
    row.status = status.value


def record_health(session: Session, status: HealthStatus) -> None:
    row = session.get(Source, status.source_id)
    if row is not None:
        row.last_health = status.model_dump(mode="json")


def check_all(
    configs: list[SourceConfig],
    settings: Settings,
    on_result: Callable[[HealthStatus], None] | None = None,
) -> list[HealthStatus]:
    results = []
    for cfg in configs:
        status = (
            HealthStatus(
                source_id=cfg.id, ok=True, detail="manual source", checked_at=datetime.now(UTC)
            )
            if cfg.kind == "manual"
            else check_source(cfg, settings)
        )
        results.append(status)
        if on_result:
            on_result(status)
    return results

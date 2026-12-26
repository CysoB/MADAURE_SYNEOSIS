"""Adding sources to the registry (shared by the CLI and the API): validate, health-check,
append to a registry file in probation, then synchronize the database."""

from __future__ import annotations

from typing import Any

import yaml

from synoesis.core.config import Settings
from synoesis.core.netguard import refuse_private_url
from synoesis.ingest.core.health import check_source
from synoesis.ingest.core.models import HealthStatus, SourceConfig, SourceStatus
from synoesis.ingest.core.registry import RegistryError, load_registry, parse_entry
from synoesis.ingest.core.sheet import missing


class SourceExistsError(ValueError):
    pass


def add_sources(
    entries: list[dict[str, Any]], settings: Settings, into: str = "local.yaml"
) -> list[tuple[SourceConfig, HealthStatus]]:
    """Raises RegistryError (invalid entry) or SourceExistsError before writing anything."""
    known = {c.id for c in load_registry(settings.sources_dir)}
    checked: list[tuple[SourceConfig, HealthStatus]] = []
    for entry in entries:
        entry = {**entry, "status": SourceStatus.probation.value}  # always enters in probation
        cfg = parse_entry(entry, into)
        for url in (cfg.url, *(getattr(cfg, "start_urls", None) or [])):
            if url:
                try:
                    refuse_private_url(url)
                except ValueError as exc:
                    raise RegistryError(f"{cfg.id}: {exc}") from exc
        if absent := missing(cfg):
            raise RegistryError(f"{into}: source {cfg.id!r} lacks {', '.join(absent)}")
        if cfg.id in known:
            raise SourceExistsError(f"source {cfg.id!r} already exists")
        checked.append((cfg, check_source(cfg, settings)))
    target = settings.sources_dir / into
    existing = yaml.safe_load(target.read_text(encoding="utf-8")) if target.exists() else []
    new = [cfg.model_dump(mode="json", exclude_none=True) for cfg, _ in checked]
    target.write_text(
        yaml.safe_dump([*(existing or []), *new], allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return checked

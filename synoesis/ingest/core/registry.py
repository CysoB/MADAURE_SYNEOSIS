"""Source registry: YAML files validated with Pydantic, connectors found via entry points."""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.sheet import complete

BUILTIN = {
    "listing": "synoesis.ingest.connectors.listing:ListingConnector",
    "bluesky": "synoesis.ingest.connectors.social:BlueskyConnector",
    "telegram": "synoesis.ingest.connectors.social:TelegramConnector",
    "usgs": "synoesis.ingest.connectors.api.usgs:USGSConnector",
    "firms": "synoesis.ingest.connectors.api.firms:FIRMSConnector",
    "ucdp": "synoesis.ingest.connectors.api.ucdp:UCDPConnector",
    "opensky": "synoesis.ingest.connectors.signals:OpenSkyConnector",
    "aisstream": "synoesis.ingest.connectors.signals:AISStreamConnector",
    "ioda": "synoesis.ingest.connectors.signals:IODAConnector",
    "portwatch": "synoesis.ingest.connectors.signals:PortWatchConnector",
    "views": "synoesis.ingest.connectors.signals:ViewsConnector",
    "gdelt_files": "synoesis.ingest.connectors.api.gdelt_files:GDELTFilesConnector",
    "gdelt_volume": "synoesis.ingest.connectors.signals:GDELTVolumeConnector",
}


class RegistryError(ValueError):
    pass


@lru_cache(maxsize=1)
def load_connectors() -> dict[str, type[Connector]]:
    connectors: dict[str, type[Connector]] = {}
    for ep in entry_points(group="synoesis.connectors"):
        connectors[ep.name] = ep.load()
    # Shipped connectors work without reinstalling the package.
    for name, target in BUILTIN.items():
        if name not in connectors:
            module, _, attribute = target.partition(":")
            connectors[name] = getattr(import_module(module), attribute)
    if not connectors:
        raise RegistryError("no connector registered: install the package (uv sync)")
    return connectors


def parse_entry(raw: dict[str, Any], origin: str = "<inline>") -> SourceConfig:
    try:
        cfg = SourceConfig.model_validate(raw)
    except ValidationError as exc:
        raise RegistryError(f"{origin}: invalid source {raw.get('id', '?')!r}: {exc}") from exc
    connectors = load_connectors()
    if cfg.kind not in connectors:
        raise RegistryError(
            f"{origin}: source {cfg.id!r} has unknown kind {cfg.kind!r} "
            f"(known: {', '.join(sorted(connectors))})"
        )
    try:
        connectors[cfg.kind].validate_config(cfg)
        cfg = complete(cfg)
    except ValueError as exc:
        raise RegistryError(f"{origin}: {exc}") from exc
    return cfg


def load_file(path: Path) -> list[SourceConfig]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        raise RegistryError(f"{path.name}: expected a list of sources")
    return [parse_entry(entry, path.name) for entry in data]


def load_registry(directory: Path) -> list[SourceConfig]:
    sources: list[SourceConfig] = []
    seen: dict[str, str] = {}
    for path in sorted(directory.glob("*.yaml")):
        for cfg in load_file(path):
            if cfg.id in seen:
                raise RegistryError(
                    f"duplicate source id {cfg.id!r} in {path.name} and {seen[cfg.id]}"
                )
            seen[cfg.id] = path.name
            sources.append(cfg)
    return sources


def build_connector(cfg: SourceConfig, ctx: Any, state: dict[str, Any] | None = None) -> Connector:
    return load_connectors()[cfg.kind](cfg, ctx, state)

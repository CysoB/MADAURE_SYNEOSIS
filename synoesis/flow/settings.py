"""Settings of the ingestion and the analysis: chosen in the application, applied without a
restart, kept with their history.

The values in force are the last row of `flow_settings`. Every program reads them again after a
few seconds. A profile replaces the values that depend on the machine and keeps the rest."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.models import FlowSetting

log = logging.getLogger(__name__)
TTL_S = 4.0
Profile = Literal["léger", "standard", "puissant", "personnalisé"]
Switch = Literal["on", "pause", "off"]
STEPS = ("embed", "entities", "rules", "llm", "translate", "recheck")
GROUPS = ("embed", "analysis", "translate", "other")
LLM_USES = ("claims", "titles", "investigations", "benches")
FAMILIES = ("agence", "média", "officiel", "ONG", "réseau social", "capteur")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _all_on() -> dict[str, Switch]:
    return dict.fromkeys(STEPS, "on")


class Hours(_Strict):
    """Hours of the machine's own clock when the program keeps quiet."""

    enabled: bool = False
    start: str = Field("08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field("19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = Field(default=[0, 1, 2, 3, 4], max_length=7)
    mode: Literal["discret", "pause"] = "discret"
    # Outside of these hours the backlog is read at full speed, whatever the cursor says.
    night_catch_up: bool = True

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        if any(d not in range(7) for d in value):
            raise ValueError("jours : 0 (lundi) à 6 (dimanche)")
        return sorted(set(value))

    def inside(self, now: datetime) -> bool:
        if not self.enabled:
            return False
        clock = f"{now:%H:%M}"
        if self.start <= self.end:
            return now.weekday() in self.days and self.start <= clock < self.end
        # Over midnight: the morning belongs to the evening before.
        if clock >= self.start:
            return now.weekday() in self.days
        return clock < self.end and (now.weekday() - 1) % 7 in self.days


class Follow(_Strict):
    """An article about one of these goes first, whatever its source."""

    countries: list[str] = Field(default=[], max_length=80)
    regions: list[str] = Field(default=[], max_length=20)
    actors: list[str] = Field(default=[], max_length=80)
    languages: list[str] = Field(default=[], max_length=20)

    @field_validator("countries")
    @classmethod
    def _codes(cls, value: list[str]) -> list[str]:
        codes = [v.strip().upper() for v in value if v.strip()]
        if any(len(c) != 2 or not c.isalpha() for c in codes):
            raise ValueError("pays : codes à deux lettres")
        return list(dict.fromkeys(codes))

    @field_validator("actors")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        names = [v.strip() for v in value if v.strip()]
        if any(len(n) < 3 for n in names):
            raise ValueError("acteurs : trois lettres au moins")
        return list(dict.fromkeys(names))


class FlowSettings(_Strict):
    # --- what runs -----------------------------------------------------------------------------
    collect: bool = False
    analyse: bool = False
    profile: Profile = "standard"
    # --- machine -------------------------------------------------------------------------------
    memory_mb: int = Field(5120, ge=2048, le=262_144)
    cores: int = Field(4, ge=1, le=128)
    gpu: bool = False
    # --- rate ----------------------------------------------------------------------------------
    intensity: int = Field(80, ge=10, le=100)  # the cursor: share of the time the machine works
    collect_per_hour: int | None = Field(None, ge=10, le=100_000)
    analyse_per_hour: int | None = Field(None, ge=10, le=100_000)
    hours: Hours = Hours()
    backlog_limit: int = Field(300, ge=20, le=100_000)
    fetchers: int = Field(4, ge=1, le=32)
    # --- steps ---------------------------------------------------------------------------------
    steps: dict[str, Switch] = Field(default_factory=_all_on)
    batch: dict[str, int] = Field(
        default_factory=lambda: {"embed": 24, "entities": 8, "rules": 12, "recheck": 40}
    )
    social: bool = True
    sensors: bool = True
    translate_scope: Literal["titres", "début", "texte"] = "début"
    translate_languages: list[str] = Field(default=[], max_length=30)  # empty: all of them
    # --- shares --------------------------------------------------------------------------------
    shares: dict[str, int] = Field(
        default_factory=lambda: {"embed": 20, "analysis": 55, "translate": 15, "other": 10}
    )
    analysis_min: int = Field(40, ge=10, le=90)  # % of the working time it can always claim
    # --- freshness, language models, disk ------------------------------------------------------
    freshness: dict[str, int] = Field(
        default_factory=lambda: {
            "agence": 30,
            "média": 30,
            "officiel": 60,
            "ONG": 120,
            "réseau social": 15,
            "capteur": 10,
        }
    )
    llm_shares: dict[str, int] = Field(
        default_factory=lambda: {
            "claims": 45,
            "titles": 15,
            "investigations": 30,
            "benches": 10,
        }
    )
    raw_days: int = Field(0, ge=0, le=3650)  # 0: raw pages are kept for ever
    disk_min_gb: int = Field(10, ge=2, le=10_000)
    follow: Follow = Follow()

    @model_validator(mode="after")
    def _complete(self) -> FlowSettings:
        for name, known, low, high in (
            ("batch", ("embed", "entities", "rules", "recheck"), 1, 500),
            ("shares", GROUPS, 1, 100),
            ("freshness", FAMILIES, 5, 10_080),
            ("llm_shares", LLM_USES, 0, 100),
        ):
            found, default = getattr(self, name), type(self).model_fields[name]
            if unknown := set(found) - set(known):
                raise ValueError(f"{name} : inconnu {', '.join(sorted(unknown))}")
            if any(not low <= v <= high for v in found.values()):
                raise ValueError(f"{name} : valeurs de {low} à {high}")
            self.__dict__[name] = {**default.get_default(call_default_factory=True), **found}
        if unknown := set(self.steps) - set(STEPS):
            raise ValueError(f"steps : inconnu {', '.join(sorted(unknown))}")
        self.__dict__["steps"] = {**dict.fromkeys(STEPS, "on"), **self.steps}
        return self

    def paused(self, now: datetime) -> bool:
        return self.hours.mode == "pause" and self.hours.inside(now)

    def quiet(self, now: datetime) -> bool:
        return self.hours.mode == "discret" and self.hours.inside(now)

    def duty(self, now: datetime) -> float:
        """Share of the time the heavy steps may work now."""
        if self.quiet(now):
            return min(0.25, self.intensity / 100)
        if self.hours.enabled and self.hours.night_catch_up:
            return 1.0
        return self.intensity / 100


# What each profile changes. Only these keys: the others belong to the user.
PROFILES: dict[str, dict[str, Any]] = {
    "léger": {
        "memory_mb": 3072, "cores": 2, "gpu": False, "intensity": 70, "fetchers": 2,
        "backlog_limit": 150, "translate_scope": "titres",
        "batch": {"embed": 12, "entities": 4, "rules": 8, "recheck": 20},
        "shares": {"embed": 20, "analysis": 65, "translate": 5, "other": 10}, "analysis_min": 50,
    },
    "standard": {
        "memory_mb": 5120, "cores": 4, "gpu": False, "intensity": 80, "fetchers": 4,
        "backlog_limit": 300, "translate_scope": "début",
        "batch": {"embed": 24, "entities": 8, "rules": 12, "recheck": 40},
        "shares": {"embed": 20, "analysis": 55, "translate": 15, "other": 10}, "analysis_min": 40,
    },
    "puissant": {
        "memory_mb": 12_288, "cores": 8, "gpu": True, "intensity": 100, "fetchers": 8,
        "backlog_limit": 1500, "translate_scope": "texte",
        "batch": {"embed": 64, "entities": 16, "rules": 24, "recheck": 80},
        "shares": {"embed": 20, "analysis": 50, "translate": 20, "other": 10}, "analysis_min": 40,
    },
}  # fmt: skip


def with_profile(now: FlowSettings, profile: str, machine: dict[str, Any]) -> FlowSettings:
    """The values of a profile, within what the machine has."""
    if profile == "personnalisé":
        return now.model_copy(update={"profile": profile})
    wanted = dict(PROFILES[profile])
    wanted["cores"] = max(1, min(wanted["cores"], machine.get("cores") or 1))
    wanted["memory_mb"] = max(2048, min(wanted["memory_mb"], int(machine["memory_mb"] * 0.75)))
    wanted["gpu"] = bool(wanted["gpu"] and (machine.get("gpu") or {}).get("usable"))
    return FlowSettings.model_validate({**now.model_dump(), **wanted, "profile": profile})


def changed(before: dict[str, Any], after: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """{setting: [old, new]}, one line per value."""
    out: dict[str, Any] = {}
    for key in after:
        old, new = before.get(key), after[key]
        if isinstance(new, dict) and isinstance(old, dict):
            out |= changed(old, new, f"{prefix}{key}.")
        elif old != new:
            out[f"{prefix}{key}"] = [old, new]
    return out


def load(session: Session) -> FlowSettings:
    row = session.scalar(select(FlowSetting).order_by(FlowSetting.id.desc()).limit(1))
    if row is None:
        return FlowSettings()
    try:
        # A key of another version is dropped rather than making every setting unreadable.
        known = {k: v for k, v in row.values.items() if k in FlowSettings.model_fields}
        return FlowSettings.model_validate(known)
    except ValueError as exc:
        log.warning("settings unreadable, default values used: %s", type(exc).__name__)
        return FlowSettings()


def save(session: Session, new: FlowSettings, actor: str) -> dict[str, Any]:
    """Writes a new row when something changed. Returns the changes."""
    first = session.scalar(select(FlowSetting.id).limit(1)) is None
    after = new.model_dump(mode="json")
    found = changed(load(session).model_dump(mode="json"), after)
    if found or first:
        session.add(FlowSetting(actor=actor[:64], values=after, changes=found))
        session.flush()
    forget()
    return found


_kept: dict[str, Any] = {}
_lock = threading.Lock()


def forget() -> None:
    _kept.clear()


def current() -> FlowSettings:
    """Settings in force. The database silent: the last ones known, else the default ones."""
    from synoesis.core.db import session_scope

    with _lock:
        if _kept and time.monotonic() - _kept["at"] < TTL_S:
            return cast(FlowSettings, _kept["value"])
        try:
            with session_scope() as session:
                value = load(session)
        except Exception as exc:
            log.warning("settings not read: %s", type(exc).__name__)
            value = _kept.get("value") or FlowSettings()
        _kept.update(at=time.monotonic(), value=value)
        return value

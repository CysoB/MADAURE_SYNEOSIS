"""Ingestion contracts: every channel produces the same `RawItem`."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

Reliability = Literal["A", "B", "C", "D", "E", "F"]
FulltextPolicy = Literal["allowed", "metadata_only", "none"]
ConnectorType = Literal["rss_sitemap", "rest_api", "websocket", "bulk_file", "imap", "html_scrape"]
QuotaPeriod = Literal["10min", "hour", "day", "month"]
AuthType = Literal[
    "none", "api_key", "token_header", "oauth2_client_credentials", "appname", "password"
]
RightsPolicy = Literal["full_text", "excerpt_link"]
SourceKind = Literal["agence", "officiel", "média", "ONG", "réseau social", "capteur"]


class SourceStatus(StrEnum):
    probation = "probation"
    active = "active"
    degraded = "degraded"
    retired = "retired"
    paused = "paused"  # by an analyst; collection stops, documents stay


class SourceConfig(BaseModel):
    """One registry entry (a YAML item). Channel parameters live at the top level, as in
    the architecture's examples; unknown keys are rejected to catch typos."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,127}$")
    name: str = ""
    kind: str
    language: str = Field(min_length=2, max_length=8)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    categories: list[str] = Field(default_factory=list)
    reliability: Reliability = "F"
    fulltext: FulltextPolicy = "metadata_only"
    schedule: str = "0 * * * *"
    license: str = "unknown"
    commercial_use: bool = False
    status: SourceStatus = SourceStatus.probation
    terms_verified_at: date | None = None
    enabled: bool = True
    # Why a source does not run (shown in the UI): disabled_by_decision,
    # disabled_missing_credentials, blocked_by_publisher.
    disabled_reason: str | None = None

    # Registry sheet. What an entry leaves out is completed from its kind (see `sheet.py`);
    # a connector never runs while a mandatory field is still missing.
    connector_type: ConnectorType | None = None
    endpoint: str | None = None
    terms_url: str | None = None
    quota_value: int | None = Field(default=None, ge=1)
    quota_period: QuotaPeriod | None = None
    auth_type: AuthType | None = None
    secret_ref: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    rights_policy: RightsPolicy | None = None
    source_kind: SourceKind | None = None

    # Channel parameters (validated per connector).
    url: HttpUrl | None = None
    urls: list[HttpUrl] = Field(default_factory=list)
    query: str | None = None
    hl: str | None = None
    gl: str | None = None
    ceid: str | None = None
    mailbox_label: str | None = None
    allowed_senders: list[str] = Field(default_factory=list)
    list_ids: list[str] = Field(default_factory=list)
    segment: Literal["single", "digest"] = "single"
    max_items: int = Field(default=100, ge=1, le=1000)
    params: dict[str, Any] = Field(default_factory=dict)
    # Channel used when the primary one keeps failing (e.g. {kind: sitemap, url: ...}).
    # Without it, web sources fall back to a Google News `site:` query.
    fallback: dict[str, Any] | None = None

    @field_validator("name", mode="after")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return value.strip()

    @property
    def display_name(self) -> str:
        return self.name or self.id

    @field_validator("schedule")
    @classmethod
    def _check_cron(cls, value: str) -> str:
        if len(value.split()) != 5:
            raise ValueError("schedule must be a 5-field cron expression")
        return value


class RawItem(BaseModel):
    """Channel-agnostic output of a connector, before any downstream processing."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    channel: str
    url: str
    title: str
    summary: str | None = None
    text: str | None = None  # body text, only when the content policy allows it
    published_at: datetime | None = None
    event_time: datetime | None = None
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw_ref: str  # MinIO key of the immutable raw object
    sha256: str  # SHA-256 of that raw object
    connector_version: str | None = None  # "<kind>/<version>"
    language: str | None = None
    content_policy: FulltextPolicy = "metadata_only"
    robots_allowed: bool | None = None
    country: str | None = None  # ISO2 given by the channel itself (APIs), if any
    metadata: dict[str, Any] = Field(default_factory=dict)


class HealthStatus(BaseModel):
    source_id: str
    ok: bool
    detail: str = ""
    latency_ms: int | None = None
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class QuarantinedItem(BaseModel):
    source_id: str
    reason: str
    raw_ref: str
    details: dict[str, Any] = Field(default_factory=dict)

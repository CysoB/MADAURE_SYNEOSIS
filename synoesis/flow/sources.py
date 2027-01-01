"""What the user asks of each source, and the time between two visits that follows from it."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Literal

from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.config import get_settings
from synoesis.core.models import Source
from synoesis.flow.settings import FlowSettings, Follow
from synoesis.ingest.core.models import SourceConfig
from synoesis.ingest.core.sheet import SIGNAL_KINDS, SOCIAL_KINDS, blocked_reason

Priority = Literal["haute", "normale", "basse"]
Mode = Literal["complet", "métadonnées"]
WEIGHT = {"basse": 0, "normale": 1, "haute": 2}
FEEDS = ("rss", "google_news", "sitemap", "gdelt_files")
METADATA = "métadonnées"  # value of Document.hold
LEAST_MIN = 10  # never more often, whatever is asked: politeness
MOST_MIN = 360  # a slowed feed is still read before its articles leave it
PERIOD_MIN = {"10min": 10, "hour": 60, "day": 1440, "month": 43_200}
LATIN_COUNTRIES = {
    "Maghreb": "DZ MA TN LY MR",
    "Sahel": "ML BF NE TD MR",
    "Afrique de l'Ouest": "BJ BF CI CV GH GM GN GW LR ML NE NG SN SL TG",
    "Afrique centrale": "CM CF TD CG CD GA GQ ST AO",
    "Corne de l'Afrique": "ET ER DJ SO SD SS KE",
    "Proche et Moyen-Orient": "IL PS LB SY JO IQ IR SA YE OM AE QA KW BH TR EG",
    "Europe": "FR DE IT ES PT BE NL LU GB IE AT CH PL CZ SK HU RO BG GR SE NO FI DK EE LV LT",
    "Europe de l'Est et Caucase": "UA BY MD RU GE AM AZ",
    "Asie de l'Est": "CN TW HK JP KR KP MN",
    "Asie du Sud": "IN PK BD LK NP AF",
    "Asie du Sud-Est": "VN TH KH LA MM MY SG ID PH",
}
REGIONS = {name: tuple(codes.split()) for name, codes in LATIN_COUNTRIES.items()}


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    priority: Priority = "normale"
    interval_min: int | None = Field(None, ge=LEAST_MIN, le=10_080)
    max_per_run: int | None = Field(None, ge=1, le=1000)
    mode: Mode = "complet"


def control_of(row: Source) -> Control:
    try:
        return Control.model_validate(row.control or {})
    except ValueError:
        return Control()


@lru_cache(maxsize=256)
def sheet_minutes(cron: str) -> int:
    """Minutes between two visits of a cron line, over a day."""
    trigger = CronTrigger.from_crontab(cron, timezone="UTC")
    start = datetime(2026, 1, 5, tzinfo=UTC)
    last, count, now = None, 0, start
    while count < 1500:
        found = trigger.get_next_fire_time(last, now)
        if found is None or found >= start + timedelta(days=1):
            break
        last, now, count = found, found + timedelta(seconds=1), count + 1
    return max(1, round(1440 / count)) if count else 10_080


def visit_minutes(
    cfg: SourceConfig, control: Control, flow: FlowSettings, per_hour: float, now: datetime
) -> int:
    """Minutes between two visits: the user's figure, else what the freshness of the family asks
    for, never under what the source allows (its quota) nor over what its sheet says."""
    sheet = sheet_minutes(cfg.schedule)
    if control.interval_min:
        wanted = control.interval_min
    else:
        wanted = sheet
        target = flow.freshness.get(cfg.source_kind or "média")
        if target and cfg.kind in FEEDS:
            # On average an article waits half of the delay. A feed that brings little is left
            # at the rhythm of its sheet, unless the user follows it.
            if control.priority == "haute":
                wanted = min(sheet, target // 2)
            elif cfg.source_kind in ("agence", "capteur") or per_hour >= 0.2:
                wanted = min(sheet, target)
        elif target and cfg.source_kind in ("capteur", "réseau social"):
            wanted = min(sheet, target)
        if flow.quiet(now) and control.priority != "haute":
            wanted *= 2
    if cfg.quota_value and cfg.quota_period:
        # Half of the quota at most for the visits: the pages and the retries need the rest.
        least = PERIOD_MIN[cfg.quota_period] / (cfg.quota_value * 0.5)
        wanted = max(wanted, round(least + 0.5))
    return max(LEAST_MIN, wanted)


def slowed(minutes: int, priority: str, backlog: int, limit: int) -> int:
    """Back-pressure: when the analysis is behind, the sources that matter least wait longer.
    Priority sources never do, and nothing is thrown away: the feed is read later."""
    if priority == "haute" or backlog <= limit:
        return minutes
    over = backlog / limit
    factor = min(4.0, over) if priority == "basse" else min(2.0, 1 + (over - 3) / 3)
    return max(minutes, min(max(minutes, MOST_MIN), round(minutes * max(1.0, factor))))


def wanted_kind(cfg: SourceConfig, flow: FlowSettings) -> bool:
    if cfg.kind in SOCIAL_KINDS:
        return flow.social
    return flow.sensors or cfg.source_kind != "capteur"


def plan(
    session: Session, flow: FlowSettings, usual: dict[str, float], now: datetime | None = None
) -> list[tuple[Source, int]]:
    """Every source that may run now, with its minutes between two visits."""
    from synoesis.ingest.core.runner import config_from_row

    now = now or datetime.now()
    settings, out = get_settings(), []
    rows = session.scalars(
        select(Source).where(Source.status.not_in(("retired", "paused"))).order_by(Source.id)
    )
    for row in rows:
        if row.kind in SIGNAL_KINDS or row.kind == "manual" or "id" not in (row.config or {}):
            continue
        try:
            cfg = config_from_row(row)
        except ValueError:
            continue
        if blocked_reason(cfg, settings) or not wanted_kind(cfg, flow):
            continue
        out.append((row, visit_minutes(cfg, control_of(row), flow, usual.get(row.id, 0.0), now)))
    return out


# --- what is followed ---------------------------------------------------------------------------


def followed_countries(follow: Follow) -> set[str]:
    return set(follow.countries) | {c for r in follow.regions for c in REGIONS.get(r, ())}


@lru_cache(maxsize=8)
def _names(actors: tuple[str, ...]) -> re.Pattern[str] | None:
    """Whole words for the scripts that separate them, anywhere for the others."""
    parts = [
        rf"(?<!\w){re.escape(a)}(?!\w)" if a[0].isascii() else re.escape(a) for a in actors if a
    ]
    return re.compile("|".join(parts), re.I) if parts else None


def weight_of(
    source_priority: str, follow: Follow, *, countries: Iterable[str], language: str | None,
    text: str,
) -> int:  # fmt: skip
    """Priority of an article: that of its source, raised when it concerns a followed subject."""
    names = _names(tuple(follow.actors))
    concerned = (
        bool(followed_countries(follow) & set(countries))
        or (language or "").split("-")[0] in {c.split("-")[0] for c in follow.languages}
        or bool(names and names.search(text[:4000]))
    )
    return 2 if concerned else WEIGHT[source_priority]

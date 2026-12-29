"""Second reading of the place of claims and events stored without a country."""

from __future__ import annotations

import re

from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import Point
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from synoesis.core.geo import detect_countries
from synoesis.core.models import Claim, Document, Event, EventUpdate, Source
from synoesis.enrich.gazetteer import PostgresGazetteer
from synoesis.enrich.geocode import (
    PRECISION_RANK,
    Geocoder,
    GeoPoint,
    country_named,
    country_point,
    near,
)
from synoesis.enrich.pipeline import source_point


def relocate(session: Session) -> dict[str, int]:
    """A claim that already has a country is left alone, and so is an event."""
    unnamed = session.scalars(select(Document).where(Document.countries == [])).all()
    named = 0
    for document in unnamed:
        found = detect_countries(f"{document.title}\n{document.text or document.summary or ''}")
        if found:
            document.countries, named = found, named + 1
    session.flush()
    geocoder = Geocoder(PostgresGazetteer(session))
    rows = session.execute(
        select(Claim, Document)
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.country_code.is_(None))
    ).all()
    located = 0
    for claim, document in rows:
        countries = list(document.countries or [])
        if raw := source_point(document.meta or {}):
            point: GeoPoint | None = near(session, raw, countries)
            claim.place = point.name if point else claim.place
        elif claim.place:
            point = geocoder.resolve(claim.place, countries, "location")
        else:
            point = country_named(claim.text)
        if point is None and len(countries) == 1:
            point = country_point(countries[0])
        if point is None or point.country_code is None:
            continue
        claim.place = claim.place or point.name
        claim.country_code, claim.precision = point.country_code, point.precision
        claim.geom = from_shape(Point(point.lon, point.lat), srid=4326)
        located += 1
    session.flush()
    events = session.scalars(select(Event).where(Event.country_code.is_(None))).all()
    moved = 0
    for event in events:
        known = session.scalars(
            select(Claim).where(Claim.event_id == event.id, Claim.country_code.is_not(None))
        ).all()
        if not known:
            continue
        first = session.scalar(
            select(EventUpdate.detail["claim_id"].astext).where(
                EventUpdate.event_id == event.id, EventUpdate.kind == "created"
            )
        )
        # At equal precision the claim that created the event gives its place.
        best = max(
            known, key=lambda c: (PRECISION_RANK.get(c.precision or "", 0), str(c.id) == first)
        )
        event.country_code, event.place_name = best.country_code, best.place
        event.geom, event.precision = best.geom, best.precision
        moved += 1
    at_sea = 0
    for event in events:
        if event.country_code is None and event.geom is not None and event.precision == "point":
            shape = to_shape(event.geom)
            point = near(session, GeoPoint("", shape.y, shape.x, None, "point"), [])
            if point.precision == "maritime":
                event.place_name, event.precision, at_sea = point.name, point.precision, at_sea + 1
    session.flush()
    supposed = suppose_country(session)
    causes = session.execute(
        select(
            case(
                (Event.precision == "maritime", "en mer"),
                (Event.geom.is_not(None), "coordonnées loin de toute ville"),
                else_="aucun lieu dans le texte",
            ),
            func.count(),
        )
        .where(Event.country_code.is_(None))
        .group_by(text("1"))
    )
    return {
        "events_at_sea": at_sea,
        "country_supposed_from_the_outlet": supposed,
        **{f"without_country: {cause}": n for cause, n in causes.tuples()},
        "documents_without_country": len(unnamed),
        "documents_named": named,
        "claims_without_country": len(rows),
        "claims_located": located,
        "events_without_country": len(events),
        "events_located": moved,
    }


# A national paper does not name its own country: « Six morts dans un accident à Dudinka ». Its
# country is then supposed, for home affairs only, and shown as supposed (`SUPPOSED`). It never
# places the event on the map and gives way to any country read in a text.
SUPPOSED = "media"
HOME_AFFAIRS = (
    "domestic_politics", "economy", "justice", "accident", "health", "energy", "society",
    "protest", "sport", "culture",
)  # fmt: skip
_AT_HOME = {
    "ar": "DZ MA TN LY MR EG SD SY IQ YE LB PS JO SA", "de": "DE AT", "en": "GB US CA AU NZ IE",
    "es": "ES MX AR CO CL PE", "fr": "FR DZ MA TN ML NE BF SN CI TD CM BJ TG GN CD", "it": "IT",
    "ja": "JP", "ko": "KR", "pl": "PL", "ru": "RU", "uk": "UA", "vi": "VN", "zh": "CN TW HK",
}  # fmt: skip
# Outlets made for readers abroad, or pages about the rest of the world.
_ABROAD = re.compile(
    r"world|international|monde|afri[qc]|asie|orient|middle-east|bbc-(?!news)|aljazeera|france24"
    r"|^rfi|^dw-|euronews|aawsat|alaraby|alquds|rt-arabic|skynews-arabia"
)


def home_country(source: Source, language: str | None) -> str | None:
    """Country a national outlet speaks of when it names none."""
    code = (language or "").split("-")[0]
    if not source.country or source.source_kind not in ("média", "agence"):
        return None
    if source.country not in _AT_HOME.get(code, "").split() or _ABROAD.search(source.id):
        return None
    return source.country


def suppose_country(session: Session, limit: int = 2000) -> int:
    """Events without any place, told only by national outlets of one same country."""
    rows = session.execute(
        select(Event, Source, Document.language)
        .join(Claim, Claim.event_id == Event.id)
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .where(
            Event.country_code.is_(None),
            Event.geom.is_(None),
            Event.category.in_(HOME_AFFAIRS),
            Document.countries == [],
        )
        .order_by(Event.created_at.desc())
        .limit(limit)
    ).tuples()
    homes: dict[Event, set[str | None]] = {}
    for event, source, language in rows:
        homes.setdefault(event, set()).add(home_country(source, language))
    supposed = 0
    for event, found in homes.items():
        if len(found) == 1 and (code := next(iter(found))):
            event.country_code, event.precision, supposed = code, SUPPOSED, supposed + 1
    session.flush()
    return supposed

"""Who controls an outlet. Only facts published by a cited reference, never a model's opinion.

`State Media Monitor` classifies state and public outlets by funding, governance and editorial
control; `Médias français, qui possède quoi` lists shareholders. An outlet found in neither
stays « non renseigné » until the analyst fills its sheet with an evidence. The group says who
owns and controls; it says nothing of a political line.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from typing import Literal, get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.core.models import Source, SourceProfileChange

Ownership = Literal[
    "state_controlled", "independent_public", "private", "partisan", "foreign_state_media"
]
GROUPS: tuple[str, ...] = get_args(Ownership)
LABELS = {
    "state_controlled": "Contrôlé par l'État",
    "independent_public": "Public indépendant",
    "private": "Privé",
    "partisan": "Partisan",
    "foreign_state_media": "Média d'État étranger",
    "unknown": "Non renseigné",
}
FIELDS = ("ownership", "owner", "funding", "type", "country")
_SMM = "https://statemediamonitor.com/"
_MD = "https://github.com/mdiplo/Medias_francais"
_PUBLIC = "financement public majoritaire ou redevance"


@dataclass(frozen=True)
class Fact:
    pattern: str  # source ids, shell style
    group: Ownership
    owner: str
    funding: str | None
    evidence: str


FACTS = (
    Fact(
        "aljazeera-*",
        "state_controlled",
        "Al Jazeera Media Network (État du Qatar)",
        None,
        _SMM + "qatar/",
    ),
    Fact("rt-arabic", "state_controlled", "RT (État russe)", None, _SMM + "russia/"),
    Fact("anadolu-*", "state_controlled", "Agence Anadolu (Turquie)", None, _SMM + "turkey/"),
    Fact("wam-ar", "state_controlled", "Emirates News Agency, WAM (Émirats)", None, _SMM + "uae/"),
    Fact(
        "skynews-arabia",
        "state_controlled",
        "IMI (Abou Dabi)",
        "surtout commercial", _SMM + "2026/06/sky-news-arabia/",
    ),
    Fact("amap-ml", "state_controlled", "AMAP (État malien)", "surtout commercial", _SMM + "mali/"),
    Fact("lesahel-ne", "state_controlled", "ONEP (État nigérien)", None, _SMM + "niger/"),
    Fact("ami-mr-ar", "state_controlled", "AMI (État mauritanien)", None, _SMM + "mauritania/"),
    Fact(
        "sidwaya",
        "state_controlled",
        "Les Éditions Sidwaya (État burkinabè)",
        None,
        _SMM + "burkina-faso/",
    ),
    Fact(
        "lapresse-tn",
        "state_controlled",
        "SNIPE-La Presse (État tunisien)",
        None,
        _SMM + "tunisia/",
    ),
    Fact(
        "gouv-bf",
        "state_controlled",
        "Gouvernement du Burkina Faso",
        None,
        "https://www.gouvernement.gov.bf/",
    ),
    Fact("primature-ml", "state_controlled", "Primature du Mali", None, "https://primature.ml/"),
    Fact(
        "gouv-tn-ar",
        "state_controlled",
        "Présidence du gouvernement tunisien",
        None,
        "http://www.pm.gov.tn/",
    ),
    Fact("bbc-*", "independent_public", "BBC (charte royale)", _PUBLIC, _SMM + "united-kingdom/"),
    Fact("dw-*", "independent_public", "Deutsche Welle", _PUBLIC, _SMM + "germany/"),
    Fact("france24-*", "independent_public", "France Médias Monde", _PUBLIC, _SMM + "france/"),
    Fact("rfi-*", "independent_public", "France Médias Monde", _PUBLIC, _SMM + "france/"),
    Fact("mc-doualiya", "independent_public", "France Médias Monde", _PUBLIC, _SMM + "france/"),
    Fact("franceinfo", "independent_public", "Radio France", _PUBLIC, _SMM + "france/"),
    Fact("nhk-*", "independent_public", "NHK", None, _SMM + "japan/"),
    Fact("nl-nhk-world", "independent_public", "NHK", None, _SMM + "japan/"),
    Fact("chinanews-*", "state_controlled", "China News Service (Front uni, PCC)", None, _SMM + "china/"),
    Fact("cna-tw-*", "independent_public", "Central News Agency (Taïwan)", "subventions publiques majoritaires", _SMM + "taiwan/"),
    Fact("focustaiwan-*", "independent_public", "Central News Agency (Taïwan)", "subventions publiques majoritaires", _SMM + "taiwan/"),
    Fact("pts-*", "independent_public", "Public Television Service Foundation", None, _SMM + "taiwan/"),
    Fact("vietnamplus-*", "state_controlled", "Vietnam News Agency (Comité central du PCV)", None, _SMM + "vietnam/"),
    Fact("nhandan-*", "state_controlled", "Nhân Dân (Comité central du PCV)", None, _SMM + "vietnam/"),
    Fact("thanhnien-*", "state_controlled", "Front de la patrie du Vietnam", None, _SMM + "vietnam/"),
    Fact("tass-*", "state_controlled", "TASS (État russe)", None, _SMM + "russia/"),
    Fact("ria-*", "state_controlled", "Rossiya Segodnya (État russe)", None, _SMM + "russia/"),
    Fact("tagesschau-*", "independent_public", "ARD", _PUBLIC, _SMM + "germany/"),
    Fact("rainews-*", "independent_public", "Radiotelevisione Italiana (RAI)", None, _SMM + "italy/"),
    Fact("ukrinform-*", "state_controlled", "Ukrinform (État ukrainien)", None, _SMM + "ukraine/"),
    Fact("lemonde-*", "private", "Groupe Le Monde", None, _MD),
    Fact("nl-lemonde-*", "private", "Groupe Le Monde", None, _MD),
    Fact("courrier-international", "private", "Groupe Le Monde", None, _MD),
    Fact("lefigaro-*", "private", "Groupe Dassault", None, _MD),
    Fact("liberation", "private", "Fonds de dotation pour une presse indépendante", None, _MD),
    Fact("la-croix", "private", "Bayard", None, _MD),
    Fact("bfmtv", "private", "CMA CGM", None, _MD),
    Fact("marianne", "private", "Czech Media Invest", None, _MD),
    Fact(
        "guardian-world",
        "private",
        "The Scott Trust Limited",
        None,
        "https://en.wikipedia.org/wiki/Scott_Trust_Limited",
    ),
)  # fmt: skip


def fact_for(source_id: str) -> Fact | None:
    return next((f for f in FACTS if fnmatch.fnmatchcase(source_id, f.pattern)), None)


def group_for(ownership: str | None, source_country: str | None, event_country: str | None) -> str:
    """A state outlet speaking of another country is a foreign state medium for that event."""
    if ownership is None:
        return "unknown"
    if (
        ownership == "state_controlled"
        and source_country
        and event_country
        and source_country != event_country
    ):
        return "foreign_state_media"
    return ownership


def write_field(
    session: Session, source: Source, field: str, value: str | None, evidence: str, actor: str
) -> bool:
    """Set one field of the sheet and keep the previous value in the history."""
    if field not in FIELDS:
        raise ValueError(f"unknown field: {field}")
    if not evidence.strip():
        raise ValueError("a source sheet only changes with an evidence")
    if field == "ownership" and value is not None and value not in GROUPS:
        raise ValueError(f"unknown ownership: {value}")
    columns = {"ownership": source.ownership, "country": source.country}
    old = columns.get(field, (source.profile.get(field) or {}).get("value"))
    known = (source.profile.get(field) or {}).get("evidence")
    if old == value and known == evidence:
        return False
    if field == "ownership":
        source.ownership = value
    elif field == "country":
        if value is not None and (len(value) != 2 or not value.isalpha()):
            raise ValueError("country is a two-letter code")
        source.country = value.upper() if value else None
    entry = {"value": value, "evidence": evidence.strip(), "actor": actor}
    source.profile = {**source.profile, field: entry}
    session.add(
        SourceProfileChange(
            source_id=source.id,
            field=field,
            old_value=old,
            new_value=value,
            evidence=evidence.strip(),
            actor=actor,
        )
    )
    return True


def seed_ownership(session: Session) -> int:
    """Fill empty sheets from the cited facts. What an analyst wrote is never replaced."""
    changed = 0
    for source in session.scalars(select(Source)):
        fact = fact_for(source.id)
        if fact is None:
            continue
        for field, value in (
            ("ownership", fact.group),
            ("owner", fact.owner),
            ("funding", fact.funding),
        ):
            if value and field not in source.profile:
                changed += write_field(session, source, field, value, fact.evidence, "registry")
    return changed

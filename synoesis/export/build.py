"""What goes into an exported document. Every free sentence passed the assertion control."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.agents.schemas import ClaimRating
from synoesis.agents.t2.ach import AchMatrix, Assessment
from synoesis.agents.t2.grounding import UNVERIFIED, Grounded, Sentence, ground
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import Verifier
from synoesis.analysis.country import CountryProfile, build_profile, country_name
from synoesis.briefs.daily import BriefFact, BriefOut
from synoesis.briefs.living import LivingBrief
from synoesis.core.models import DailyBrief, Investigation, Source, Watchlist, WatchlistBrief
from synoesis.export.document import Reference, Report, clean

VERDICTS = {
    "supported": "vérifiée",
    "weak": UNVERIFIED,
    "contradicted": "contredite par une preuve",
    "unsupported": "retirée",
    None: UNVERIFIED,
}
STATUSES = {
    "verified_fact": "fait vérifié",
    "reported_claim": "propos rapporté",
    "inference": "déduction",
    "prediction": "prévision",
    "hypothesis": "hypothèse",
    "unknown": "statut inconnu",
}
RELATIONS = {"consistent": "cohérente", "inconsistent": "incohérente", "neutral": "neutre"}
LEVELS = {
    "single_source": "source unique",
    "corroborated": "corroboré",
    "widely_reported": "largement rapporté",
}
METHOD = [
    "Les sources sont publiques et gratuites. Leurs textes sont traités comme des données, "
    "jamais comme des instructions.",
    "Fiabilité de la source : lettre de A (fiable) à F (non jugeable). Crédibilité de "
    "l'information : chiffre de 1 (confirmée) à 6 (non jugeable). Les deux ne sont jamais "
    "combinées.",
    "Une phrase sans affirmation vérifiée derrière elle est retirée ; une phrase partiellement "
    f"appuyée porte la mention « {UNVERIFIED} ».",
    "Les probabilités viennent du moteur statistique, et le code fixe les mots qui les "
    "expriment. Le niveau de confiance décrit la qualité des preuves, pas la probabilité.",
    "Une donnée absente est écrite comme absente, jamais comme zéro.",
]


class NotFound(LookupError):
    pass


def rating_note(verdict: str | None, status: str | None, rating: ClaimRating | None) -> str:
    parts = [VERDICTS.get(verdict, UNVERIFIED)]
    if status:
        parts.append(STATUSES.get(status, status))
    if rating:
        parts.append(f"cotation {rating.source_reliability}{rating.credibility}")
        parts.append(f"confiance {rating.confidence} ({rating.confidence_reason})")
    else:
        parts.append("non cotée")
    return " · ".join(parts)


def percent(value: float | None) -> str:
    if value is None:
        return "non établie"
    if 0 < value < 0.01 or 0.99 < value < 1:  # rounding must not announce a certainty
        return "moins de 1\u00a0%" if value < 0.5 else "plus de 99\u00a0%"
    return f"{value * 100:.0f}\u00a0%"


def _date(value: str | datetime | None) -> datetime | None:
    if isinstance(value, datetime) or value is None:
        return value
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


# --- investigations -------------------------------------------------------------------------


def grounded_answer(result: dict[str, Any], verifier: Callable[[], Verifier]) -> Grounded:
    """Stored control when there is one; investigations older than it are checked now."""
    if result.get("sentences") is not None:
        return Grounded(
            sentences=[Sentence.model_validate(s) for s in result["sentences"]],
            removed=result.get("removed_sentences") or [],
        )
    claims = [T2Claim.model_validate(c) for c in result.get("claims") or []]
    if not any(c.verdict == "supported" for c in claims):
        return ground(result.get("answer") or "", claims, Verifier(None))
    return ground(result.get("answer") or "", claims, verifier())


def investigation_report(
    session: Session, ref: uuid.UUID, verifier: Callable[[], Verifier]
) -> Report:
    row = session.get(Investigation, ref)
    if row is None or not row.result:
        raise NotFound("investigation without result")
    result = row.result
    report = Report(row.question, "Investigation", datetime.now(UTC), method=list(METHOD))
    done = row.finished_at or row.created_at
    report.subtitle = f"Investigation du {done:%d/%m/%Y à %H:%M} UTC" + (
        " · résultat partiel" if row.partial else ""
    )
    evidence = {e["id"]: Evidence.model_validate(e) for e in result.get("evidence") or []}
    ids = {e.source_id for e in evidence.values() if e.source_id}
    names = dict(session.execute(select(Source.id, Source.name).where(Source.id.in_(ids))).all())

    def refs(keys: list[str]) -> list[int]:
        out = []
        for e in (evidence[k] for k in keys if k in evidence):
            out.append(
                report.cite(
                    Reference(
                        title=(e.title or e.text)[:160],
                        source=names.get(e.source_id or "", e.source_id or _KINDS.get(e.kind, "")),
                        url=e.url,
                        published=_date(e.published_at),
                        grade=e.reliability,
                    )
                )
            )
        return list(dict.fromkeys(out))

    claims = [T2Claim.model_validate(c) for c in result.get("claims") or []]
    answer = grounded_answer(result, verifier)
    report.add("heading", "Réponse")
    for sentence in answer.sentences:
        keys = [k for i in sentence.claims if i < len(claims) for k in claims[i].evidence_ids]
        suffix = "" if sentence.status == "supported" else f" [{UNVERIFIED}]"
        report.add("text", sentence.text + suffix, refs=refs(keys))
    if not answer.sentences:
        report.add("text", "Aucune phrase de la réponse ne repose sur une affirmation vérifiée.")
    if answer.removed:
        report.add(
            "muted", f"{len(answer.removed)} phrase(s) sans affirmation vérifiée retirée(s)."
        )

    if row.assessment:
        _assessment(report, Assessment.model_validate(row.assessment), claims, refs)
    if claims:
        report.add("heading", "Affirmations et cotation")
        for claim in claims:
            report.add(
                "claim",
                claim.text,
                refs=refs(claim.evidence_ids),
                note=rating_note(claim.verdict, claim.epistemic_status, claim.rating),
            )
    if row.ach:
        _matrix(report, AchMatrix.model_validate(row.ach), refs)
    if row.assessment is None:
        report.method.append(
            "Investigation antérieure à l'évaluation structurée : ni jugements clés, ni "
            "hypothèses rivales n'ont été produits."
        )
    return report


_KINDS = {
    "event": "événement SYNOESIS",
    "relation": "relation du graphe",
    "forecast": "prévision SYNOESIS",
    "signal": "signal mesuré",
}


def _assessment(
    report: Report, found: Assessment, claims: list[T2Claim], refs: Callable[[list[str]], list[int]]
) -> None:
    report.add("heading", "Évaluation")
    if found.confidence:
        report.add("text", f"Confiance : {found.confidence} ({found.confidence_reason}).")
    for judgement in found.judgements:
        keys = claims[judgement.claim].evidence_ids if judgement.claim < len(claims) else []
        note = f"Probabilité : {judgement.term}"
        if judgement.probability is not None:
            note += f" ({percent(judgement.probability)})"
        note += f" · confiance {judgement.confidence or 'non établie'}"
        report.add("claim", judgement.text, refs=refs(keys), note=note)
    if not found.judgements:
        report.add("text", "Aucun jugement clé : aucune affirmation vérifiée.")
    for title, items in (
        ("Hypothèses clés", found.assumptions),
        ("Indicateurs à surveiller", found.indicators),
    ):
        if items:
            report.add("heading", f"{title} (proposés par le modèle)")
            for item in items:
                report.add("bullet", f"{item} [{UNVERIFIED}]")
    if found.gaps:
        report.add("heading", "Lacunes")
        for gap in found.gaps:
            report.add("bullet", gap)


def _matrix(report: Report, matrix: AchMatrix, refs: Callable[[list[str]], list[int]]) -> None:
    report.add("heading", "Hypothèses rivales")
    for h in matrix.hypotheses:
        rank = f"rang {h.rank}" if h.rank else "non classée"
        report.add(
            "claim",
            f"{h.id}. {h.text}",
            note=f"{rank} · {h.inconsistent} incohérence(s), {h.consistent} cohérence(s), "
            f"{h.neutral} neutre(s), {h.unread} non lue(s)",
        )
    cells = {(c.evidence_id, c.hypothesis_id): c for c in matrix.cells}
    rows = []
    for e in matrix.evidence:
        numbers = "".join(f"[{n}]" for n in refs([e.id]))
        row = [f"{numbers} {clean(e.title)[:110]}".strip()]
        for h in matrix.hypotheses:
            cell = cells.get((e.id, h.id))
            row.append(
                "non lue"
                if cell is None
                else RELATIONS[cell.relation] + (" (analyste)" if cell.edited_by else "")
            )
        rows.append(row)
    if rows and matrix.hypotheses:
        report.add(
            "table",
            headers=["Preuve", *(h.id for h in matrix.hypotheses)],
            rows=rows,
            widths=[46, *([54 // len(matrix.hypotheses)] * len(matrix.hypotheses))],
        )
    report.add(
        "muted",
        "L'hypothèse qui résiste le mieux est celle qui a le moins de preuves incohérentes ; "
        "ce classement n'est pas une probabilité.",
    )


# --- briefs ---------------------------------------------------------------------------------


def _facts(session: Session, report: Report, facts: list[BriefFact]) -> None:
    ids = {c.source_id for f in facts for c in f.citations}
    names = dict(session.execute(select(Source.id, Source.name).where(Source.id.in_(ids))).all())
    for fact in facts:
        refs = [
            report.cite(
                Reference(
                    c.title,
                    names.get(c.source_id, c.source_id),
                    c.url,
                    c.published_at,
                    fact.rating.source_reliability if fact.rating else None,
                )
            )
            for c in fact.citations
        ]
        suffix = "" if fact.verdict == "supported" else f" [{UNVERIFIED}]"
        where = f"{country_name(fact.country_code)} · " if fact.country_code else ""
        origin = "" if fact.generated else " · texte repris de la source"
        report.add(
            "claim",
            fact.sentence + suffix,
            refs=list(dict.fromkeys(refs)),
            note=where
            + LEVELS.get(fact.confirmation_level, fact.confirmation_level)
            + " · "
            + rating_note(fact.verdict, None, fact.rating)
            + origin,
        )
    if not facts:
        report.add("text", "Aucun fait vérifiable sur la période.")


def brief_report(session: Session, ref: str) -> Report:
    query = select(DailyBrief).order_by(DailyBrief.generated_at.desc()).limit(1)
    if ref != "latest":
        query = select(DailyBrief).where(DailyBrief.id == uuid.UUID(ref))
    row = session.scalar(query)
    if row is None:
        raise NotFound("no brief")
    brief = BriefOut.model_validate(row.payload)
    report = Report(
        f"Brief du {row.generated_at:%d/%m/%Y}",
        "Brief du jour",
        datetime.now(UTC),
        f"Rédigé le {row.generated_at:%d/%m/%Y à %H:%M} UTC, période du "
        f"{row.window_from:%d/%m %H:%M} au {row.window_to:%d/%m %H:%M} UTC",
        method=list(METHOD),
    )
    report.add("heading", "Faits")
    _facts(session, report, brief.facts)
    if brief.changes:
        report.add("heading", "Ce qui a changé")
        for change in brief.changes:
            report.add("bullet", change.text)
    if brief.note:
        report.add("muted", brief.note)
    if brief.removed:
        report.add("muted", f"{brief.removed} phrase(s) non vérifiée(s) retirée(s).")
    return report


def watchlist_report(session: Session, ref: uuid.UUID, version: int | None = None) -> Report:
    watchlist = session.get(Watchlist, ref)
    query = select(WatchlistBrief).where(WatchlistBrief.watchlist_id == ref)
    if version is not None:
        query = query.where(WatchlistBrief.version == version)
    row = session.scalar(query.order_by(WatchlistBrief.version.desc()).limit(1))
    if watchlist is None or row is None:
        raise NotFound("no living brief for this watchlist")
    brief = LivingBrief.model_validate(row.payload)
    report = Report(
        f"Brief vivant : {watchlist.name}",
        "Brief de surveillance",
        datetime.now(UTC),
        f"Version {brief.version} du {brief.generated_at:%d/%m/%Y à %H:%M} UTC, période du "
        f"{brief.window_from:%d/%m/%Y} au {brief.window_to:%d/%m/%Y}",
        method=list(METHOD),
    )
    report.add("heading", "Situation")
    _facts(session, report, brief.facts)
    for title, items in (
        ("Entrés depuis la version précédente", brief.added),
        ("Sortis depuis la version précédente", brief.dropped),
    ):
        if items:
            report.add("heading", title)
            for item in items:
                report.add("bullet", item)
    return report


# --- country profile ------------------------------------------------------------------------


def country_report(session: Session, code: str) -> Report:
    p = build_profile(session, code)
    if not (p.documents or p.events or p.synoesis or p.views or p.scenarios):
        raise NotFound("nothing collected about this country")
    report = Report(
        f"Profil-pays : {p.name}",
        "Profil-pays",
        p.generated_at,
        f"Fenêtre du {p.window_from:%d/%m/%Y} au {p.window_to:%d/%m/%Y} · {p.documents} "
        f"document(s) collecté(s), {p.events} événement(s)",
        method=[*METHOD, p.views_definition],
    )
    report.add("heading", "Situation")
    for event in p.recent:
        number = report.cite(
            Reference(
                event.title,
                event.source_name,
                event.url,
                event.published_at,
                event.rating.source_reliability,
            )
        )
        when = f"{event.at:%d/%m/%Y}" if event.at else "date inconnue"
        report.add(
            "claim",
            event.text,
            refs=[number],
            note=f"{when} · {LEVELS.get(event.confirmation_level, event.confirmation_level)} · "
            + rating_note(None, event.status, event.rating).replace(
                UNVERIFIED, "texte de la source", 1
            ),
        )
    if not p.recent:
        report.add("text", "Aucun événement citable sur la période.")
    if p.actors:
        report.add("heading", "Acteurs les plus cités")
        report.add(
            "table",
            headers=["Acteur", "Type", "Documents"],
            rows=[[a.name, _ACTORS.get(a.kind, a.kind), str(a.documents)] for a in p.actors],
            widths=[60, 25, 15],
        )
    if p.categories:
        report.add("heading", "Tendances")
        report.add(
            "table",
            headers=["Catégorie", "30 derniers jours", "30 jours précédents"],
            rows=[
                [
                    CATEGORIES.get(c.category, c.category),
                    str(c.last_30),
                    "non couvert" if c.previous_30 is None else str(c.previous_30),
                ]
                for c in p.categories
            ],
            widths=[50, 25, 25],
        )
    _forecasts(report, p)
    if p.scenarios:
        report.add("heading", "Scénarios")
        for s in p.scenarios:
            band = (
                "probabilité non établie"
                if s.probability_low is None or s.probability_high is None
                else f"{s.term}, {percent(s.probability_low)} à {percent(s.probability_high)}"
            )
            report.add("claim", f"{s.title}. {s.narrative} [{UNVERIFIED}]", note=band)
            for item in s.indicators:
                report.add("bullet", f"Indicateur : {item}")
    if p.sources:
        report.add("heading", "Sources qui couvrent le pays")
        report.add(
            "table",
            headers=["Source", "Langue", "Fiabilité", "Documents"],
            rows=[
                [s.name, s.language or "inconnue", s.reliability, str(s.documents)]
                for s in p.sources
            ],
            widths=[52, 16, 16, 16],
        )
    report.add("heading", "Lacunes")
    for gap in p.gaps or ["Aucune lacune détectée par le code."]:
        report.add("bullet", gap)
    return report


def _forecasts(report: Report, p: CountryProfile) -> None:
    report.add("heading", "Prévisions SYNOESIS")
    for f in p.synoesis:
        note = f"émise le {f.issued_at:%d/%m/%Y}, échéance {f.resolves_at:%d/%m/%Y}"
        if f.note:
            note += f" · {f.note}"
        value = "non prévisible avec les données actuelles"
        if f.probability is not None:
            value = f"{f.term} ({percent(f.probability)})"
        report.add("claim", f"{f.title} : {value}", note=note)
    if not p.synoesis:
        report.add("text", "Aucune.")
    report.add("heading", "Prévisions VIEWS (autre question, non fusionnée)")
    if p.views:
        report.add(
            "table",
            headers=["Mois", "Probabilité", "Morts attendus"],
            rows=[
                [
                    f"{v.month:%m/%Y}",
                    "absente" if v.probability is None else f"{v.term} ({percent(v.probability)})",
                    "absent" if v.expected_fatalities is None else f"{v.expected_fatalities:.1f}",
                ]
                for v in p.views
            ],
            widths=[20, 55, 25],
        )
    else:
        report.add("text", "Aucune.")


_ACTORS = {"person": "personne", "organization": "organisation", "armed_group": "groupe armé"}
CATEGORIES = {
    "political_violence": "Violence politique",
    "protest": "Mobilisation",
    "diplomacy": "Diplomatie",
    "domestic_politics": "Politique intérieure",
    "defense": "Défense",
    "justice": "Justice et criminalité",
    "economy": "Économie",
    "energy": "Énergie",
    "technology": "Technologie",
    "natural_disaster": "Catastrophe naturelle",
    "accident": "Accident",
    "cyber": "Cyber",
    "sport": "Sport",
    "health": "Santé",
    "society": "Société",
    "culture": "Culture",
    "other": "Autre",
}

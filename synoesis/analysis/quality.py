"""Quality measures from manual annotations and checks on stored rows.

The T2 faithfulness score is reported as stored. The verifier thresholds are not changed.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from synoesis.analysis.reading import stance_of
from synoesis.core.models import (
    Claim,
    Document,
    Event,
    EventCorrelation,
    FactionHypothesis,
    Investigation,
    QualityRun,
    Relation,
)

ANNOTATIONS = Path(__file__).resolve().parents[2] / "eval" / "annotations.json"


def _annotations() -> dict:
    if not ANNOTATIONS.exists():
        return {"classification": [], "search": []}
    return json.loads(ANNOTATIONS.read_text(encoding="utf-8"))


def diagnose_investigation(item: Investigation) -> dict:
    result = item.result or {}
    removed = result.get("removed_claims") or []
    evidence_ids = {row.get("id") for row in result.get("evidence") or []}
    claims = []
    for claim in removed:
        cited = claim.get("evidence_ids") or []
        missing = [item_id for item_id in cited if item_id not in evidence_ids]
        claims.append(
            {
                "text": claim.get("text"),
                "verdict": claim.get("verdict"),
                "note": claim.get("note"),
                "origins_note": claim.get("note"),
                "missing_evidence": missing,
            }
        )
    return {
        "id": str(item.id),
        "question": item.question,
        "faithfulness": item.faithfulness,
        "kept_claims": len(result.get("claims") or []),
        "removed": claims,
        "rule": "faithfulness = part des assertions du brouillon dont le verdict est "
        "supported. Une assertion retirée compte comme un échec.",
    }


def _category_scores(rows: list[dict]) -> dict:
    labels = sorted({row["gold"] for row in rows} | {row["lexical"] for row in rows})
    out = {}
    for label in labels:
        tp = sum(1 for row in rows if row["gold"] == label and row["lexical"] == label)
        fp = sum(1 for row in rows if row["gold"] != label and row["lexical"] == label)
        fn = sum(1 for row in rows if row["gold"] == label and row["lexical"] != label)
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = None
        if precision is not None and recall is not None and precision + recall:
            f1 = round(2 * precision * recall / (precision + recall), 3)
        out[label] = {
            "precision": None if precision is None else round(precision, 3),
            "recall": None if recall is None else round(recall, 3),
            "f1": f1,
            "support": tp + fn,
        }
    return out


def evaluate(session: Session) -> dict:
    gold = _annotations()
    labeled = gold.get("classification") or []
    lexical_hits = 0
    llm_hits = 0
    llm_seen = 0
    rows = []
    for item in labeled:
        event = session.get(Event, uuid.UUID(item["event_id"]))
        if event is None:
            continue
        lexical_ok = event.category == item["category"]
        lexical_hits += int(lexical_ok)
        llm_ok = None
        if event.llm_category:
            llm_seen += 1
            llm_ok = event.llm_category == item["category"]
            llm_hits += int(llm_ok)
        rows.append(
            {
                "event_id": item["event_id"],
                "gold": item["category"],
                "lexical": event.category,
                "llm": event.llm_category,
                "lexical_ok": lexical_ok,
                "llm_ok": llm_ok,
            }
        )
    stance_rows = list(
        session.scalars(
            select(Relation)
            .where(Relation.relation_type == "stance", Relation.recorded_to.is_(None))
            .limit(40)
        )
    )
    stance_ok = 0
    stance_checked = 0
    for relation in stance_rows:
        claims = list(session.scalars(select(Claim).where(Claim.id.in_(relation.claim_ids or []))))
        if not claims:
            continue
        stance_checked += 1
        found = stance_of(" ".join(f"{claim.text} {claim.quote or ''}" for claim in claims))
        if found and found.stance == relation.label:
            stance_ok += 1
    correlations = list(
        session.scalars(
            select(EventCorrelation).where(EventCorrelation.recorded_to.is_(None)).limit(40)
        )
    )
    grounded = 0
    causal_from_similarity = 0
    for row in correlations:
        left = session.get(Event, row.left_event_id)
        right = session.get(Event, row.right_event_id)
        if left is None or right is None:
            continue
        shared = set(left.entity_ids or []) & set(right.entity_ids or [])
        if row.kind == "thematic" or shared or row.source_ids:
            grounded += 1
        if row.kind == "documented_causality" and "similar" in (row.explanation or "").lower():
            causal_from_similarity += 1
    communities = list(
        session.scalars(
            select(FactionHypothesis).where(
                FactionHypothesis.recorded_to.is_(None),
                FactionHypothesis.method == "graph-community-v1",
            )
        )
    )
    investigations = list(
        session.scalars(select(Investigation).where(Investigation.faithfulness.is_not(None)))
    )
    faith = [item.faithfulness or 0.0 for item in investigations]
    failed = next((item for item in investigations if item.faithfulness == 0.0), None)
    translated = 0
    translation_ok = 0
    for document in session.scalars(select(Document)):
        cached = ((document.meta or {}).get("translations") or {}).get("fr")
        if not isinstance(cached, dict):
            continue
        translated += 1
        if cached.get("title") and document.title:
            translation_ok += 1
    search_hits = 0
    search_total = 0
    for item in gold.get("search") or []:
        search_total += 1
        from synoesis.analysis.synonyms import expand

        found = None
        for term in expand(item["query"]):
            found = session.scalar(select(Event.id).where(Event.title.ilike(f"%{term}%")).limit(1))
            if found is not None:
                break
        if found is not None:
            search_hits += 1
    metrics = {
        "classification": {
            "labeled": len(rows),
            "lexical_precision": round(lexical_hits / len(rows), 3) if rows else None,
            "llm_precision": round(llm_hits / llm_seen, 3) if llm_seen else None,
            "by_category": _category_scores(rows),
            "llm_labeled": llm_seen,
            "rows": rows,
        },
        "relations": {
            "stance_checked": stance_checked,
            "stance_consistent": round(stance_ok / stance_checked, 3) if stance_checked else None,
        },
        "correlations": {
            "checked": len(correlations),
            "grounded": grounded,
            "similarity_stored_as_cause": causal_from_similarity,
        },
        "communities": {
            "open": len(communities),
            "modularity": [row.detail.get("modularity") for row in communities[:8]],
        },
        "investigations": {
            "count": len(faith),
            "mean_faithfulness": round(sum(faith) / len(faith), 3) if faith else None,
            "t2_zero": diagnose_investigation(failed) if failed else None,
        },
        "translations": {
            "cached_fr": translated,
            "original_kept_and_title_present": translation_ok,
        },
        "search": {
            "queries": search_total,
            "lexical_hit": search_hits,
        },
        "events": session.scalar(select(func.count()).select_from(Event)) or 0,
    }
    run = QualityRun(metrics=metrics, notes=gold.get("annotator") or "")
    session.add(run)
    session.flush()
    return metrics

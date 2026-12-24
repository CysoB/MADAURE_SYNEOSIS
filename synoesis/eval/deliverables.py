"""Suites of the v0.5 deliverables: coverage comparison, exported files, rival hypotheses."""

from __future__ import annotations

import io
import logging
import random
import re
import time
import uuid
from collections import Counter
from typing import Any

import numpy as np
from sqlalchemy import select

from synoesis.core.config import Settings
from synoesis.eval.metrics import SuiteResult, by_language, labels, mean, percentile, rate
from synoesis.eval.schemas import AchItem, CoverageItem, load_items

log = logging.getLogger(__name__)
DRAWS = 1000  # simulated events per check of the blind spot test
EVENT_SIZE = 20
MAX_INVESTIGATIONS = 5
COUNTRIES = ("DZ", "TN", "ML", "EG")


def _blind_spots(usual: Counter[str]) -> dict[str, float | None]:
    """No label needed: events drawn from the usual mix must raise no alarm; the same events
    without their largest known group must raise one."""
    from synoesis.analysis.coverage import gauges

    known = [k for k in usual if k != "unknown"]
    if len(known) < 2:
        return {"false_blind_rate": None, "blind_detection_rate": None}
    rng = random.Random(5)
    keys, weights = list(usual), list(usual.values())
    muted = max(known, key=lambda k: usual[k])
    rest = [k for k in keys if k != muted]
    alarms = found = 0
    for _ in range(DRAWS):
        plain = Counter(rng.choices(keys, weights, k=EVENT_SIZE))
        alarms += any(g.blind for g in gauges(plain, {}, usual, str))
        silent = Counter(rng.choices(rest, [usual[k] for k in rest], k=EVENT_SIZE))
        found += any(g.blind and g.key == muted for g in gauges(silent, {}, usual, str))
    return {"false_blind_rate": rate(alarms, DRAWS), "blind_detection_rate": rate(found, DRAWS)}


def run_coverage(settings: Settings) -> SuiteResult:
    """Alignment of statements, headline check, and the statistics of the blind spots."""
    from synoesis.analysis.coverage import Atom, align, check_headline, conflicts_between, overview
    from synoesis.api.deps import shared_nli
    from synoesis.core.db import session_scope
    from synoesis.processing.embeddings import embedder_from_settings

    nli = shared_nli()
    if nli is None:
        raise RuntimeError("NLI_BACKEND=none: nothing to measure")
    items = load_items("coverage", CoverageItem)
    embedder = embedder_from_settings(settings)
    got: dict[str, str] = {}
    for item in items:
        if item.kind == "headline":
            got[item.id] = check_headline(item.a, [item.b], nli)[0]
            continue
        vectors = np.asarray(embedder.embed([item.a, item.b]), dtype=np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        atoms = [
            Atom(text, name, f"source-{name}", name, vector)
            for text, name, vector in zip((item.a, item.b), "ab", vectors, strict=True)
        ]
        clusters = align(atoms, nli)
        if len(clusters) == 1:
            got[item.id] = "same"
        else:
            got[item.id] = "conflict" if conflicts_between(clusters, nli) else "distinct"
    hit = {i.id: float(got[i.id] == i.expected) for i in items}
    pairs = [i for i in items if i.kind == "pair"]
    headlines = [i for i in items if i.kind == "headline"]

    def recall(rows: list[CoverageItem], expected: str) -> float | None:
        return mean(hit[i.id] for i in rows if i.expected == expected)

    with session_scope(readonly=True) as session:
        usual = Counter({g.group: g.documents_30d for g in overview(session).groups})
    return SuiteResult(
        {
            "pair_accuracy": mean(hit[i.id] for i in pairs),
            "same_recall": recall(pairs, "same"),
            "conflict_recall": recall(pairs, "conflict"),
            "distinct_recall": recall(pairs, "distinct"),
            # The costly mistake: two opposite statements shown as one shared fact.
            "conflicts_merged": sum(
                i.expected == "conflict" and got[i.id] == "same" for i in pairs
            ),
            "headline_accuracy": mean(hit[i.id] for i in headlines),
            **_blind_spots(usual),
            "by_language": {
                "pair_accuracy": by_language(pairs, lambda i: hit[i.id]),
                "headline_accuracy": by_language(headlines, lambda i: hit[i.id]),
            },
            "errors": [
                {"id": i.id, "expected": i.expected, "got": got[i.id]}
                for i in items
                if not hit[i.id]
            ],
            **labels(items, hit),
        },
        len(items),
        f"{embedder.model_name} + {settings.nli_model}",
        "coverage-1",
    )


def _export_faults(report: Any, docx: bytes, pdf: bytes) -> list[str]:
    from docx import Document

    from synoesis.agents.t2.grounding import UNVERIFIED

    faults = []
    known = range(1, len(report.references) + 1)
    cited = [n for block in report.blocks for n in block.refs]
    if any(n not in known for n in cited):
        faults.append("renvoi vers une source absente")
    section = ""
    for block in report.blocks:
        if block.kind == "heading":
            section = block.text
        elif section == "Réponse" and block.kind == "text" and not block.refs:
            if UNVERIFIED not in block.text and "Aucune phrase" not in block.text:
                faults.append("phrase sans citation ni mention « non vérifiée »")
        elif block.kind == "claim" and not block.note:
            faults.append("affirmation sans cotation")
    if any(not r.url and not r.source for r in report.references):
        faults.append("source sans adresse ni nom")
    if not report.method:
        faults.append("méthode absente")
    opened = Document(io.BytesIO(docx))
    text = "\n".join(
        [p.text for p in opened.paragraphs]
        + [c.text for t in opened.tables for row in t.rows for c in row.cells]
    )
    if "Méthode" not in text or (report.references and "Sources" not in text):
        faults.append("DOCX : méthode ou sources absentes")
    if any(f"[{n}]" not in text for n in set(cited)):
        faults.append("DOCX : renvoi perdu")
    if not pdf.startswith(b"%PDF") or b"%%EOF" not in pdf[-1024:]:
        faults.append("PDF illisible")
    if re.search(r"\b(None|nan|null)\b", text):
        faults.append("valeur manquante écrite telle quelle")
    return sorted(set(faults))


def run_export(settings: Settings) -> SuiteResult:
    """The real deliverables of the database, in both formats, against the rules they obey."""
    from synoesis.api.deps import light_verifier
    from synoesis.core.db import session_scope
    from synoesis.core.models import Investigation, WatchlistBrief
    from synoesis.export import document
    from synoesis.export.build import (
        NotFound,
        brief_report,
        country_report,
        investigation_report,
        watchlist_report,
    )

    with session_scope(readonly=True) as session:
        investigations = session.scalars(
            select(Investigation.id)
            .where(Investigation.status == "done", Investigation.result.is_not(None))
            .order_by(Investigation.created_at.desc())
            .limit(MAX_INVESTIGATIONS)
        ).all()
        watchlists = session.scalars(select(WatchlistBrief.watchlist_id).distinct().limit(2)).all()
    jobs: list[tuple[str, Any]] = [
        *(
            (f"investigation {i}", lambda s, i=i: investigation_report(s, i, light_verifier))
            for i in investigations
        ),
        ("brief", lambda s: brief_report(s, "latest")),
        *((f"watchlist {w}", lambda s, w=w: watchlist_report(s, w)) for w in watchlists),
        *((f"country {c}", lambda s, c=c: country_report(s, c)) for c in COUNTRIES),
    ]
    rows, seconds, missing = [], [], []
    for name, build in jobs:
        started = time.perf_counter()
        try:
            with session_scope(readonly=True) as session:
                report = build(session)
        except NotFound:
            missing.append(name)
            continue
        docx, pdf = document.render(report, "docx"), document.render(report, "pdf")
        seconds.append(time.perf_counter() - started)
        rows.append(
            {
                "id": name,
                "faults": _export_faults(report, docx, pdf),
                "references": len(report.references),
                "docx_kb": len(docx) // 1024,
                "pdf_kb": len(pdf) // 1024,
            }
        )
    return SuiteResult(
        {
            "conformity": rate(sum(not r["faults"] for r in rows), len(rows)),
            "latency_p50_s": percentile(seconds, 0.5),
            "rows": rows,
            "nothing_to_export": missing,
            "label_sources": ["règles"],  # checks written in code: no label involved
        },
        len(rows),
        "python-docx + fpdf2",
    )


def run_ach(settings: Settings) -> SuiteResult:
    """The real model on small cases written for the test, whose evidence points one way."""
    from synoesis.agents.t2.ach import build_matrix
    from synoesis.agents.t2.protocol import Evidence
    from synoesis.analysis.estimative import find_terms
    from synoesis.api.deps import shared_nli
    from synoesis.llm.budgets import Budget
    from synoesis.llm.provider import build_provider
    from synoesis.processing.embeddings import embedder_from_settings

    items = load_items("ach", AchItem)
    provider, nli = build_provider(settings), shared_nli()
    embedder = embedder_from_settings(settings)
    rows: list[dict[str, Any]] = []
    first: dict[str, float] = {}
    sound: dict[str, float] = {}
    model = settings.llm_model_light
    for item in items:
        evidence = {
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"{item.id}-{n}")): Evidence(
                id=f"{item.id}-{n}", kind="chunk", text=text, reliability="B"
            )
            for n, text in enumerate(item.evidence)
        }
        budget = Budget(8000, 2, 90)
        try:
            matrix, _, _ = build_matrix(provider, item.question, [], evidence, nli, budget)
        except Exception as exc:  # a refused call is not a wrong matrix
            rows.append({"id": item.id, "error": type(exc).__name__})
            log.warning("ach %s: %s", item.id, type(exc).__name__)
            continue
        model = matrix.model or model
        leaders = [h.text for h in matrix.hypotheses if h.rank == 1]
        cells = len(matrix.hypotheses) * len(matrix.evidence)
        sound[item.id] = float(
            len(matrix.hypotheses) >= 2
            and all(c.evidence_id in evidence for c in matrix.cells)
            and not any(find_terms(h.text) for h in matrix.hypotheses)
        )
        if leaders:
            vectors = np.asarray(
                embedder.embed([item.favoured, item.rejected, *leaders]), dtype=np.float32
            )
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
            good, bad = vectors[2:] @ vectors[0], vectors[2:] @ vectors[1]
            # Every hypothesis ranked first must read as the favoured one.
            first[item.id] = float(bool((good > bad).all()))
        rows.append(
            {
                "id": item.id,
                "hypotheses": [(h.rank, h.text[:120]) for h in matrix.hypotheses],
                "read_share": rate(len(matrix.cells), cells),
            }
        )
    measured = [i for i in items if i.id in first]
    return SuiteResult(
        {
            "conformity": mean(sound.values()),
            "favoured_first_rate": mean(first.values()),
            "read_share": mean(r["read_share"] for r in rows if r.get("read_share") is not None),
            "by_language": {"favoured_first_rate": by_language(measured, lambda i: first[i.id])},
            "provider_failures": [r["id"] for r in rows if "error" in r],
            "rows": rows,
            **labels(items, first),
        },
        len(sound),
        model,
        "t2.hypotheses",
    )

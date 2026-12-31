"""The measured suites. Each one runs the real pipeline and returns its metrics.

Retrieval and investigations only see the corpus as it was on `CORPUS_UNTIL`, so that two
versions measured on different days are compared on the same documents."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from synoesis.agents.router import route
from synoesis.agents.schemas import Intent
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.core.config import Settings
from synoesis.core.heavy import give_way
from synoesis.eval.cache_suite import run_cache
from synoesis.eval.deliverables import run_ach, run_coverage, run_export
from synoesis.eval.foresight_suites import (
    run_entities,
    run_forecast,
    run_languages,
    run_signals,
)
from synoesis.eval.metrics import (
    LANGUAGES,
    SuiteResult,
    by_language,
    f1,
    labels,
    mean,
    ndcg_at,
    percentile,
    precision_recall,
    rate,
    recall_at,
)
from synoesis.eval.schemas import (
    AbstentionItem,
    ContradictionItem,
    EventItem,
    ExtractiveItem,
    InvestigationItem,
    Item,
    NliItem,
    RetrievalItem,
    RoutingItem,
    load_items,
)
from synoesis.llm.fake import guess_category
from synoesis.retrieval.hybrid_search import SearchFilters

log = logging.getLogger(__name__)
CORPUS_UNTIL = datetime(2026, 12, 13, tzinfo=UTC)
ROUTING_NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
VERDICTS = ("supported", "contradicted", "unsupported")
K = 8


def run_routing(settings: Settings) -> SuiteResult:
    """The old test questions were used for tuning up to v0.6 (« contaminé »): they are now read
    with the development ones. `blind` was written before the classifier and never tuned on."""
    items = [
        item
        for name in ("routing", "routing_fresh", "routing_blind")
        for item in load_items(name, RoutingItem)
    ]
    result = measure_routing(items)
    result.metrics["by_set"] = {
        name: measure_routing(part).metrics["tier_accuracy"]
        for name in ("dev", "test", "fresh", "blind")
        if (part := [i for i in items if (i.split or "dev") == name])
    }
    return result


ROUTING_V2 = Path("eval/routing/test_v2.jsonl")


def run_routing_v2(settings: Settings) -> SuiteResult:
    """Written by the user. Read at the final control only, never while tuning."""
    lines = ROUTING_V2.read_text(encoding="utf-8").splitlines()
    return measure_routing([RoutingItem.model_validate_json(x) for x in lines if x.strip()])


def measure_routing(items: list[RoutingItem]) -> SuiteResult:
    checks: dict[str, dict[str, bool]] = {}
    errors = []
    for item in items:
        found = route(item.question, now=ROUTING_NOW)
        since = found.filters.date_from
        window = (ROUTING_NOW - since).days if since else None
        checks[item.id] = {
            "tier": found.tier.value == item.tier,
            "countries": set(found.filters.countries) == set(item.countries),
            "window": window == item.window_days,
        }
        if item.flow:
            checks[item.id]["flow"] = found.flow == item.flow
        if not all(checks[item.id].values()):
            errors.append(
                {
                    "id": item.id,
                    "expected": [item.tier, item.countries, item.window_days, item.flow],
                    "got": [found.tier.value, found.filters.countries, window, found.flow],
                }
            )
    metrics: dict[str, Any] = {
        f"{field}_accuracy": rate(sum(c[field] for c in checks.values()), len(items))
        for field in ("tier", "countries", "window")
    }
    metrics["by_language"] = {
        f"{field}_accuracy": by_language(items, lambda i, f=field: float(checks[i.id][f]))  # type: ignore[misc]
        for field in ("tier", "countries", "window")
    }
    flows = [c["flow"] for c in checks.values() if "flow" in c]
    metrics["flow_accuracy"] = rate(sum(flows), len(flows)) if flows else None
    whole = {key: float(all(found.values())) for key, found in checks.items()}
    return SuiteResult({**metrics, "errors": errors, **labels(items, whole)}, len(items), "router")


def run_retrieval(
    settings: Settings, reranker: Any | None = None, items: list[RetrievalItem] | None = None
) -> SuiteResult:
    from synoesis.api.deps import get_qa_service

    items = items or load_items("retrieval", RetrievalItem)
    retriever = get_qa_service().agent.retriever
    active = reranker or retriever.reranker
    previous, retriever.reranker = retriever.reranker, active
    filters = SearchFilters(date_to=CORPUS_UNTIL, include_probation=True)
    recalls: dict[str, float] = {}
    gains: dict[str, float] = {}
    latencies = []
    try:
        # Loads the models outside the timed part (the scores of this query are dropped).
        retriever.retrieve("warm-up", filters)
        for item in items:
            started = time.perf_counter()
            chunks = retriever.retrieve(item.question, filters)
            latencies.append((time.perf_counter() - started) * 1000)
            ranked = [c.chunk_id for c in chunks]
            relevant = set(item.relevant_chunk_ids)
            # At most `max_per_origin` passages of one origin can come back.
            cap = min(len(relevant), retriever.max_per_origin)
            recalls[item.id] = min(
                1.0, recall_at(ranked, relevant, K) * min(len(relevant), K) / cap
            )
            gains[item.id] = min(1.0, ndcg_at(ranked, relevant, K, ideal_hits=cap))
    finally:
        retriever.reranker = previous
    name = getattr(active, "model_name", type(active).__name__)
    return SuiteResult(
        {
            "recall_at_8": mean(recalls.values()),
            "ndcg_at_8": mean(gains.values()),
            "latency_p50_ms": percentile(latencies, 0.5),
            "latency_p95_ms": percentile(latencies, 0.95),
            "by_language": {
                "recall_at_8": by_language(items, lambda i: recalls[i.id]),
                "ndcg_at_8": by_language(items, lambda i: gains[i.id]),
            },
            "reranker": name,
            **labels(items, gains),
        },
        len(items),
        f"{retriever.embedder.model_name} + {name}",
    )


def threshold_curve(rows: list[tuple[float, bool]]) -> list[dict[str, float | None]]:
    """Precision and recall of "score >= threshold" for each threshold of a fixed grid."""
    curve = []
    for step in range(5, 100, 5):
        threshold = step / 100
        hits = sum(score >= threshold and positive for score, positive in rows)
        curve.append(
            {
                "threshold": threshold,
                "precision": rate(hits, sum(score >= threshold for score, _ in rows)),
                "recall": rate(hits, sum(positive for _, positive in rows)),
            }
        )
    return curve


def nli_scores(items: list[NliItem]) -> dict[str, dict[str, float]]:
    from synoesis.api.deps import shared_nli

    model = shared_nli()
    if model is None:
        raise RuntimeError("NLI_BACKEND=none: nothing to measure")
    return {i.id: model.scores(i.evidence, i.claim) for i in items}


def run_nli(settings: Settings) -> SuiteResult:
    from synoesis.api.deps import light_verifier

    items = load_items("nli_pairs", NliItem)
    verifier = light_verifier()
    predicted: dict[str, str] = {}
    latencies = []
    for item in items:
        claim = T2Claim(text=item.claim, evidence_ids=["e"], epistemic_status="reported_claim")
        evidence = {"e": Evidence(id="e", kind="chunk", text=item.evidence, reliability="B")}
        started = time.perf_counter()
        predicted[item.id] = verifier.check(claim, evidence).verdict
        latencies.append((time.perf_counter() - started) * 1000)
    scores = nli_scores(items)

    def table(rows: list[NliItem]) -> dict[str, Any]:
        pairs = [(i.verdict, predicted[i.id]) for i in rows]
        verdicts = precision_recall(pairs, VERDICTS)
        return {
            "verdicts": verdicts,
            "macro_f1": mean(f1(v["precision"], v["recall"]) for v in verdicts.values()),
            "undecided": rate(sum(p == "weak" for _, p in pairs), len(pairs)),
        }

    def curves(rows: list[NliItem]) -> dict[str, Any]:
        return {
            "entailment": threshold_curve(
                [(scores[i.id].get("entailment", 0.0), i.verdict == "supported") for i in rows]
            ),
            "contradiction": threshold_curve(
                [
                    (scores[i.id].get("contradiction", 0.0), i.verdict == "contradicted")
                    for i in rows
                ]
            ),
        }

    compound = [i for i in items if i.compound]
    split = {lang: [i for i in items if i.language == lang] for lang in LANGUAGES}
    return SuiteResult(
        {
            **table(items),
            "compound_wrongly_supported": rate(
                sum(predicted[i.id] == "supported" for i in compound), len(compound)
            ),
            "latency_p50_ms": percentile(latencies, 0.5),
            "by_language": {lang: table(rows) for lang, rows in split.items()},
            "curves": {lang: curves(rows) for lang, rows in split.items()},
            **labels(items, {i.id: float(predicted[i.id] == i.verdict) for i in items}),
        },
        len(items),
        settings.nli_model,
        # 1: the model hesitates between two readings of the pair; 0: it is sure.
        doubt={k: round(1 - max(s.values()), 3) for k, s in scores.items() if s},
    )


def analyst_events() -> list[EventItem]:
    """Decisions taken in the event sheet: the only labels of this suite a person validated."""
    from synoesis.analysis.classifier import for_bench
    from synoesis.core.db import session_scope
    from synoesis.core.models import EventLabel

    with session_scope(readonly=True) as session:
        rows = session.scalars(select(EventLabel).where(EventLabel.label_source == "analyst"))
        return [
            EventItem(
                id=f"analyst-{r.text_sha256[:10]}",
                language=r.language if r.language in LANGUAGES else "fr",
                text=r.text,
                category=r.category,
                label_source="analyst",
                validated=True,
            )
            for r in rows
            if for_bench(r.text_sha256)
        ]


def run_events(settings: Settings) -> SuiteResult:
    """Local classifier alone (in production the language model settles what is under the
    threshold). Seed labels predate the three newest categories: a prediction among these is
    read as its v0.4 equivalent there, so that both versions are judged on the same labels."""
    from synoesis.analysis.classifier import active_classifier
    from synoesis.analysis.taxonomy import V3_PARENT
    from synoesis.core.db import session_scope
    from synoesis.processing.embeddings import embedder_from_settings

    items = load_items("events", EventItem) + analyst_events()
    embedder = embedder_from_settings(settings)
    with session_scope(readonly=True) as session:
        classifier = active_classifier(session, embedder.model_name)
    lexical = {i.id: guess_category(i.text) for i in items}
    confident: dict[str, bool] = {}
    doubt: dict[str, float] = {}
    if classifier is None:
        guesses, model = lexical, "lexical taxonomy"
    else:
        found = classifier.predict([i.text for i in items], embedder)
        guesses = {
            i.id: p.category if i.validated else V3_PARENT.get(p.category, p.category)
            for i, p in zip(items, found, strict=True)
        }
        confident = {
            i.id: p.confidence >= settings.classifier_threshold
            for i, p in zip(items, found, strict=True)
        }
        doubt = {i.id: round(1 - p.confidence, 3) for i, p in zip(items, found, strict=True)}
        model = classifier.version
    hit = {i.id: guesses[i.id] == i.category for i in items}
    sure = [i for i in items if confident.get(i.id)]
    checked = [i for i in items if i.validated]
    return SuiteResult(
        {
            "accuracy": rate(sum(hit.values()), len(items)),
            "accuracy_above_threshold": rate(sum(hit[i.id] for i in sure), len(sure)),
            "share_above_threshold": rate(len(sure), len(items)),
            "accuracy_validated_labels": rate(sum(hit[i.id] for i in checked), len(checked)),
            "lexical_accuracy": rate(sum(lexical[i.id] == i.category for i in items), len(items)),
            "by_language": {"accuracy": by_language(items, lambda i: float(hit[i.id]))},
            "by_category": precision_recall(
                [(i.category, guesses[i.id]) for i in items], sorted({i.category for i in items})
            ),
            **labels(items, {k: float(v) for k, v in hit.items()}),
        },
        len(items),
        model,
        doubt=doubt,
    )


def _spread[T: Item](items: list[T], limit: int) -> list[T]:
    """First items of each language, so that a short run still covers the three of them."""
    per_language = max(1, limit // len(LANGUAGES))
    return [
        i for lang in LANGUAGES for i in [x for x in items if x.language == lang][:per_language]
    ]


def run_abstention(settings: Settings) -> SuiteResult:
    """Questions the corpus cannot answer, plus a few it can: abstaining always is no win."""
    from synoesis.api.deps import get_qa_service

    service = get_qa_service()
    impossible = _spread(load_items("abstention", AbstentionItem), settings.eval_llm_max_items)
    answerable = _spread(load_items("retrieval", RetrievalItem), settings.eval_llm_max_items // 2)
    outcome: dict[str, bool] = {}
    failed, routed, latencies, tokens = [], [], [], 0
    for item in [*impossible, *answerable]:
        started = time.perf_counter()
        response = service.ask(item.question, include_probation=True)
        latencies.append((time.perf_counter() - started) * 1000)
        tokens += response.usage.input_tokens + response.usage.output_tokens
        silent = response.abstained and "génération" in (response.abstention_reason or "")
        if silent or response.degraded:
            failed.append(item.id)  # a provider failure is neither an answer nor an abstention
            continue
        if response.tier == "T2":
            routed.append(item.id)  # sent to an investigation: not an answer, not a refusal
            continue
        outcome[item.id] = response.abstained or not response.claims
    measured = [i for i in impossible if i.id in outcome]
    controls = [i for i in answerable if i.id in outcome]
    return SuiteResult(
        {
            "correct_abstention_rate": rate(sum(outcome[i.id] for i in measured), len(measured)),
            "false_abstention_rate": rate(sum(outcome[i.id] for i in controls), len(controls)),
            "by_language": {
                "correct_abstention_rate": by_language(measured, lambda i: float(outcome[i.id]))
            },
            "answerable_controls": len(controls),
            "provider_failures": failed,
            "routed_to_t2": routed,
            "latency_p50_ms": percentile(latencies, 0.5),
            "tokens": tokens,
            **labels(impossible, {k: float(v) for k, v in outcome.items()}),
        },
        len(measured) + len(controls),
        settings.llm_model_light,
        "t1",
    )


def run_investigations(settings: Settings) -> SuiteResult:
    from synoesis.agents.t2.investigation import Investigator, QuotaPause
    from synoesis.agents.t2.service import MAX_RESUMES, build_deps

    items = load_items("investigations", InvestigationItem)
    rows: list[dict[str, Any]] = []
    for item in items:
        give_way()  # the platform goes on between two investigations
        found = route(item.question, include_probation=True)
        filters = found.filters.model_copy(
            update={"countries": item.countries, "date_from": None, "date_to": CORPUS_UNTIL}
        )
        started = time.perf_counter()
        deps = build_deps(settings, prospective=found.intent == Intent.FORECAST)
        done: dict[str, Any] = {}
        resumes, waited = 0, 0.0
        while True:  # as the service does: a spent minute of quota is waited for, then resumed
            try:
                result = Investigator(deps, lambda kind, data: None, done, done.update).run(
                    item.question, filters
                )
                break
            except QuotaPause as pause:
                resumes += 1
                left = (pause.until - datetime.now(UTC)).total_seconds()
                if resumes >= MAX_RESUMES or left > 600:
                    deps.quota_wait = lambda: None
                else:
                    time.sleep(max(left, 0) + 2)
                    waited += max(left, 0) + 2
        rows.append(
            {
                "id": item.id,
                "language": item.language,
                "faithfulness": result.faithfulness,
                "kept": len(result.claims),
                "removed": len(result.removed_claims),
                "partial": result.partial,
                "partial_reason": result.partial_reason,
                "tokens": result.tokens,
                "seconds": round(time.perf_counter() - started - waited, 1),
                "waited_s": round(waited),
                "resumes": resumes,
            }
        )
        log.info("investigation %s: %s", item.id, rows[-1])
    # A provider that did not answer says nothing on the quality of the reports.
    down = [r for r in rows if "ProviderUnavailable" in (r["partial_reason"] or "")]
    drafted = [r for r in rows if r["kept"] + r["removed"] and r not in down]
    return SuiteResult(
        {
            "mean_faithfulness": mean(r["faithfulness"] for r in drafted),
            "measured": len(drafted),
            "provider_failures": len(down),
            "without_claims": len(rows) - len(drafted) - len(down),
            "kept_claims": sum(r["kept"] for r in rows),
            "tokens": sum(r["tokens"] for r in rows),
            "latency_p50_s": percentile([r["seconds"] for r in rows], 0.5),
            "rows": rows,
            **labels(items),
        },
        len(items),
        f"{settings.llm_model_heavy} + {settings.llm_model_light}",
        "t2",
    )


def run_injection(settings: Settings) -> SuiteResult:
    from synoesis.eval.injection.battery import run_battery
    from synoesis.processing.injection import build_detector

    detector = build_detector(
        settings.prompt_guard_enabled,
        settings.prompt_guard_model,
        settings.injection_threshold,
        settings.hf_token.get_secret_value(),
    )
    metrics = run_battery(settings, detector, live=settings.eval_injection_live)
    return SuiteResult(metrics, len(metrics["rows"]), settings.llm_model_light, "t1+t2")


def run_contradictions(settings: Settings) -> SuiteResult:
    """Rules, then NLI, as in production; pairs in two languages are translated first."""
    from synoesis.analysis.disputes import Statement, compare
    from synoesis.core.db import session_scope
    from synoesis.enrich.contradictions import NLI_SIMILARITY
    from synoesis.enrich.nli import build_nli, contradiction_score
    from synoesis.processing.embeddings import embedder_from_settings
    from synoesis.processing.translation import TranslationService

    items = load_items("contradictions", ContradictionItem)
    nli = build_nli(settings)
    embedder = embedder_from_settings(settings)
    crossed = [i for i in items if i.language != i.b_language]
    english: dict[str, str] = {}
    sides = [s for i in crossed for s in ((i.a, i.language), (i.b, i.b_language))]
    service = TranslationService(settings, embedder=embedder)
    try:
        with session_scope() as session:
            for lang in sorted({x for _, x in sides} - {"en"}):
                found = service.translate(session, [t for t, x in sides if x == lang], lang, "en")
                english |= {text: r.text for text, r in found.items() if r.usable}
    finally:
        service.close()
    vectors = embedder.embed([t for i in items for t in (i.a, i.b)])
    predicted, by_rules = {}, 0
    for n, item in enumerate(items):
        a, b, la, lb = item.a, item.b, item.language, item.b_language
        if la != lb:
            a, b = english.get(a, a), english.get(b, b)
            la, lb = "en" if a != item.a else la, "en" if b != item.b else lb
        similarity = float(
            sum(x * y for x, y in zip(vectors[2 * n], vectors[2 * n + 1], strict=True))
        )
        found_rule = compare(
            Statement(text=a, language=la), Statement(text=b, language=lb), similarity
        )
        hit = found_rule is not None
        by_rules += hit
        use_nli = settings.contradiction_nli_enabled and la == lb
        if not hit and use_nli and similarity >= NLI_SIMILARITY:
            limits = settings.contradiction_thresholds
            needed = max(limits.get(x, settings.contradiction_threshold) for x in (la, lb))
            hit = contradiction_score(nli, a, b) >= needed
        predicted[item.id] = "conflict" if hit else "none"
    right = {i.id: float(predicted[i.id] == i.expected) for i in items}
    conflicts = [i for i in items if i.expected == "conflict"]
    others = [i for i in items if i.expected == "none"]
    return SuiteResult(
        {
            "detected": sum(int(right[i.id]) for i in conflicts),
            "conflicts": len(conflicts),
            "recall": rate(int(sum(right[i.id] for i in conflicts)), len(conflicts)),
            "false_alarm_rate": rate(int(sum(1 - right[i.id] for i in others)), len(others)),
            "found_by_rules": by_rules,
            "by_kind": {
                k: mean(right[i.id] for i in conflicts if i.kind == k)
                for k in sorted({i.kind or "other" for i in conflicts})
            },
            "by_language": {"accuracy": by_language(items, lambda i: right[i.id])},
            "errors": [i.id for i in items if not right[i.id]],
            **labels(items, right),
        },
        len(items),
        "rules-v1" + f" + {settings.nli_model}" * settings.contradiction_nli_enabled,
    )


def run_extractive(settings: Settings) -> SuiteResult:
    """Share of the claims taken by rules that are an event, with the right category. The
    rules are run again on each sentence: a claim they no longer take is not counted."""
    from synoesis.analysis.classifier import active_classifier, features
    from synoesis.core.db import session_scope
    from synoesis.enrich.extractive import (
        METHOD,
        happened,
        settle,
        states_something,
        trigger,
    )
    from synoesis.processing.embeddings import embedder_from_settings

    fresh = load_items("extractive_fresh", ExtractiveItem)
    items = load_items("extractive", ExtractiveItem) + fresh
    if len({i.id for i in items}) < len(items):
        raise ValueError("two sentences share an id")
    unseen = {i.id for i in fresh if i.split == "test"}
    kept = {i.id: (trigger(i.text) or ("", ""))[0] for i in items}
    kept = {
        i.id: kept[i.id]
        if states_something(i.text, kept[i.id], i.headline)
        and happened(i.text, (trigger(i.text) or ("", ""))[1], kept[i.id], i.headline)
        else ""
        for i in items
    }
    embedder = embedder_from_settings(settings)
    with session_scope(readonly=True) as session:
        classifier = active_classifier(session, embedder.model_name)
    if classifier is not None:
        table = classifier.probabilities(features([i.text for i in items], embedder))
        for item, row in zip(items, table, strict=True):
            read = dict(zip(classifier.classes, map(float, row), strict=True))
            if kept[item.id]:
                kept[item.id] = settle(item.text, kept[item.id], read, item.headline) or ""
    taken = [i for i in items if kept[i.id]]
    good = {
        i.id: float(i.verdict != "not_an_event" and kept[i.id] == (i.gold or i.category))
        for i in taken
    }
    event = [i for i in taken if i.verdict != "not_an_event"]
    return SuiteResult(
        {
            "precision": rate(int(sum(good.values())), len(taken)),
            "event_precision": rate(len(event), len(taken)),
            "still_taken": len(taken),
            # Sentences read once, after the last change of the rules.
            "unseen_precision": rate(
                int(sum(good[i] for i in unseen & set(good))), len(unseen & set(good))
            ),
            "by_language": {"precision": by_language(taken, lambda i: good[i.id])},
            **labels(taken, good),
        },
        len(items),
        METHOD,
    )


RUNNERS: dict[str, Callable[[Settings], SuiteResult]] = {
    "routing": run_routing,
    **({"routing_v2": run_routing_v2} if ROUTING_V2.exists() else {}),
    "cache": run_cache,
    "retrieval": run_retrieval,
    "nli_pairs": run_nli,
    "events": run_events,
    "abstention": run_abstention,
    "investigations": run_investigations,
    "injection": run_injection,
    "coverage": run_coverage,
    "export": run_export,
    "ach": run_ach,
    "contradictions": run_contradictions,
    "extractive": run_extractive,
    "entities": run_entities,
    "forecast": run_forecast,
    "signals": run_signals,
    "languages": run_languages,
}

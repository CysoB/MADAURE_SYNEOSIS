"""Local event classifier: logistic regression on the embeddings already used for search.

It is trained on labels distilled from the language model and on the analyst's decisions
(which weigh more). The model is only asked when the local confidence is too low. Weights are
stored in PostgreSQL as plain arrays (no pickled object is ever loaded).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from synoesis.analysis.taxonomy import CATEGORIES, acled_type, plover_type
from synoesis.core.config import Settings
from synoesis.core.models import AuditLog, ClassifierVersion, Event, EventLabel, EventUpdate
from synoesis.llm.fake import match_categories
from synoesis.processing.embeddings import Embedder

log = logging.getLogger(__name__)
LOCAL = "local-classifier"
ANALYST_WEIGHT = 5.0
HINT_WEIGHT = 0.35  # keyword cues, small beside a unit-length embedding
MIN_LABELS = 80


def label_text(title: str | None, body: str | None) -> str:
    title, body = (title or "").strip(), (body or "").strip()
    return (
        title[:400] if body.startswith(title[:60]) or not body else f"{title[:300]}\n{body[:300]}"
    )


def text_sha(text: str) -> str:
    return hashlib.sha256(" ".join(text.casefold().split()).encode()).hexdigest()


def features(texts: list[str], embedder: Embedder) -> np.ndarray:
    vectors = np.asarray(embedder.embed(texts), dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
    hints = np.zeros((len(texts), len(CATEGORIES)), dtype=np.float32)
    for row, text in enumerate(texts):
        for name in match_categories(text):
            if name != "other":
                hints[row, CATEGORIES.index(name)] = HINT_WEIGHT
    return np.hstack([vectors, hints])


@dataclass(frozen=True)
class Prediction:
    category: str
    confidence: float
    version: str


@dataclass
class LocalClassifier:
    version: str
    embedding_model: str
    classes: list[str]
    coef: np.ndarray
    intercept: np.ndarray

    def probabilities(self, x: np.ndarray) -> np.ndarray:
        scores = x @ self.coef.T + self.intercept
        scores -= scores.max(axis=1, keepdims=True)
        exp = np.exp(scores)
        return exp / exp.sum(axis=1, keepdims=True)

    def predict(self, texts: list[str], embedder: Embedder) -> list[Prediction]:
        if not texts:
            return []
        table = self.probabilities(features(texts, embedder))
        best = table.argmax(axis=1)
        return [
            Prediction(self.classes[i], round(float(row[i]), 3), self.version)
            for i, row in zip(best, table, strict=True)
        ]

    def dump(self) -> bytes:
        buffer = io.BytesIO()
        np.savez_compressed(
            buffer, classes=np.array(self.classes), coef=self.coef, intercept=self.intercept
        )
        return buffer.getvalue()

    @classmethod
    def load(cls, version: str, embedding_model: str, data: bytes) -> LocalClassifier:
        with np.load(io.BytesIO(data), allow_pickle=False) as arrays:
            return cls(
                version,
                embedding_model,
                [str(c) for c in arrays["classes"]],
                arrays["coef"],
                arrays["intercept"],
            )


_cache: dict[str, LocalClassifier | None] = {}
_lock = threading.Lock()


def active_classifier(session: Session, embedding_model: str) -> LocalClassifier | None:
    """Current version, or None when none was trained for this embedding model."""
    version = session.scalar(
        select(ClassifierVersion.version).where(
            ClassifierVersion.active.is_(True), ClassifierVersion.embedding_model == embedding_model
        )
    )
    if version is None:
        return None
    with _lock:
        if version not in _cache:
            row = session.get(ClassifierVersion, version)
            assert row is not None
            _cache.clear()
            _cache[version] = LocalClassifier.load(version, embedding_model, row.weights)
        return _cache[version]


def _fit(x: np.ndarray, y: np.ndarray, weights: np.ndarray, c: float) -> Any:
    from sklearn.linear_model import LogisticRegression

    return LogisticRegression(C=c, max_iter=2000, class_weight="balanced").fit(x, y, weights)


def _cross_validate(
    x: np.ndarray, y: np.ndarray, weights: np.ndarray, c: float
) -> tuple[np.ndarray, np.ndarray]:
    """Out-of-fold prediction and confidence of every example."""
    from sklearn.model_selection import StratifiedKFold

    folds = StratifiedKFold(5, shuffle=True, random_state=7)
    predicted, confidence = np.empty(len(y), dtype=y.dtype), np.zeros(len(y))
    for train, test in folds.split(x, y):
        model = _fit(x[train], y[train], weights[train], c)
        table = model.predict_proba(x[test])
        predicted[test] = model.classes_[table.argmax(axis=1)]
        confidence[test] = table.max(axis=1)
    return predicted, confidence


def for_bench(sha: str) -> bool:
    """One analyst decision in two feeds the `events` bench, the others the training set. The
    text itself decides, so an example never changes side."""
    return int(sha[-1], 16) % 2 == 0


def held_out_texts() -> set[str]:
    """Texts of the `events` bench: never used for training."""
    from synoesis.eval.schemas import EventItem, load_items

    return {text_sha(i.text) for i in load_items("events", EventItem)}


def add_label(session: Session, text: str, category: str, source: str, **extra: Any) -> None:
    """One label per text and origin; a newer decision replaces the older one."""
    sha = text_sha(text)
    row = session.scalar(
        select(EventLabel).where(EventLabel.text_sha256 == sha, EventLabel.label_source == source)
    )
    if row is None:
        row = EventLabel(text=text, text_sha256=sha, label_source=source, category=category)
        session.add(row)
    row.category = category
    for name, value in extra.items():
        setattr(row, name, value)


def decide(session: Session, event: Event, category: str, actor: str = "analyst") -> None:
    before = event.category
    set_category(
        session, event, category, model=actor, version=None, confidence=None, status="validated"
    )
    add_label(session, event_text(event), category, "analyst", event_id=event.id)
    session.add(
        AuditLog(
            actor=actor,
            action="event.category",
            target=str(event.id),
            details={"from": before, "to": category, "validated_as_is": before == category},
        )
    )


def train(session: Session, settings: Settings, embedder: Embedder) -> dict[str, Any]:
    excluded = held_out_texts()
    chosen: dict[str, EventLabel] = {}
    for label in session.scalars(select(EventLabel).order_by(EventLabel.id)):
        if label.text_sha256 in excluded or label.category not in CATEGORIES:
            continue
        if label.label_source == "analyst" and for_bench(label.text_sha256):
            excluded.add(label.text_sha256)
            chosen.pop(label.text_sha256, None)
            continue
        current = chosen.get(label.text_sha256)
        if current is None or label.label_source == "analyst":
            chosen[label.text_sha256] = label
    counts = Counter(label.category for label in chosen.values())
    # A class with fewer than 5 examples cannot be cross-validated: it is left out.
    rows = [label for label in chosen.values() if counts[label.category] >= 5]
    if len(rows) < MIN_LABELS:
        raise ValueError(f"{len(rows)} usable label(s), {MIN_LABELS} needed")
    # A near-copy of a bench text would leak its answer as well.
    x = features([r.text for r in rows], embedder)
    from synoesis.eval.schemas import EventItem, load_items

    bench = features([i.text for i in load_items("events", EventItem)], embedder)
    keep = (x[:, : -len(CATEGORIES)] @ bench[:, : -len(CATEGORIES)].T).max(axis=1) < 0.92
    leaked = int((~keep).sum())
    x, rows = x[keep], [r for r, ok in zip(rows, keep, strict=True) if ok]
    y = np.array([r.category for r in rows])
    weights = np.array([ANALYST_WEIGHT if r.label_source == "analyst" else 1.0 for r in rows])

    results = {}
    for c in (1.0, 3.0, 10.0, 30.0):
        predicted, confidence = _cross_validate(x, y, weights, c)
        results[c] = (float((predicted == y).mean()), predicted, confidence)
    best = max(results, key=lambda c: results[c][0])
    accuracy, predicted, confidence = results[best]
    model = _fit(x, y, weights, best)
    sure = confidence >= settings.classifier_threshold
    names = [str(c) for c in model.classes_]
    matrix = [[int(((y == t) & (predicted == p)).sum()) for p in names] for t in names]
    version = f"clf-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    metrics = {
        "labels": len(rows),
        "analyst_labels": sum(r.label_source == "analyst" for r in rows),
        "llm_labels": sum(r.label_source == "llm" for r in rows),
        "excluded_near_bench": leaked,
        "cv_accuracy": round(accuracy, 3),
        "cv_accuracy_above_threshold": round(float((predicted == y)[sure].mean()), 3)
        if sure.any()
        else None,
        "share_above_threshold": round(float(sure.mean()), 3),
        "threshold": settings.classifier_threshold,
        "c": best,
        "classes": names,
        "confusion": matrix,
        "per_class": Counter(y.tolist()),
    }
    local = LocalClassifier(
        version,
        embedder.model_name,
        names,
        model.coef_.astype(np.float32),
        model.intercept_.astype(np.float32),
    )
    session.execute(update(ClassifierVersion).values(active=False))
    session.add(
        ClassifierVersion(
            version=version,
            embedding_model=embedder.model_name,
            weights=local.dump(),
            metrics=json.loads(json.dumps(metrics)),
            active=True,
        )
    )
    session.flush()
    return {"version": version, **metrics}


def set_category(
    session: Session,
    event: Event,
    category: str,
    *,
    model: str,
    version: str | None,
    confidence: float | None,
    status: str = "automatic",
) -> bool:
    """Write a category with its origin and its history. An analyst's choice is final."""
    if event.category_status == "validated" and status != "validated":
        return False
    text = f"{event.title or ''} {event.description or ''}"
    changed = event.category != category
    if changed:
        event.prior_category = event.prior_category or event.category
        session.add(
            EventUpdate(
                event_id=event.id,
                kind="reclassified",
                at=datetime.now(UTC),
                detail={
                    "from": event.category,
                    "to": category,
                    "model": model,
                    "version": version,
                    "confidence": confidence,
                },
            )
        )
    event.category, event.category_status = category, status
    event.category_model, event.category_version = model, version
    event.category_confidence = confidence
    event.plover_type = plover_type(category, text)
    event.acled_type = acled_type(category, text)
    return changed


def event_text(event: Event) -> str:
    return label_text(event.title, event.description)


def classify_events(
    session: Session,
    events: list[Event],
    settings: Settings,
    embedder: Embedder,
    ask_model: bool = True,
) -> dict[str, Any]:
    """Local model first. Under the threshold the model's own label is kept when there is
    one, otherwise the event waits for the language model in the queue."""
    from synoesis.enrich.records import RECORD
    from synoesis.llm.queue import BATCH, enqueue_tasks

    # The category of a dataset record is a fact of the dataset: nothing to guess.
    for event in (fixed := [e for e in events if e.category_model == RECORD]):
        set_category(session, event, event.category, model=RECORD, version=None, confidence=None)
    events = [e for e in events if e.category_model != RECORD]
    classifier = active_classifier(session, embedder.model_name)
    stats = {"changed": 0, "kept": len(fixed), "local": 0, "queued": 0}
    if not events:
        return {**stats, "version": classifier.version if classifier else None}
    if classifier is None:
        for event in events:
            set_category(
                session, event, event.category, model=event.category_model or "claim", version=None,
                confidence=None,
            )  # fmt: skip
        return {**stats, "version": None}
    waiting = []
    guesses = classifier.predict([event_text(e) for e in events], embedder)
    for event, guess in zip(events, guesses, strict=True):
        if guess.confidence >= settings.classifier_threshold:
            changed = set_category(
                session, event, guess.category, model=LOCAL, version=guess.version,
                confidence=guess.confidence,
            )  # fmt: skip
            stats["local"] += 1
        else:
            # The language model's own label, given while reading the claim, comes next.
            known = event.llm_category or event.category
            changed = set_category(
                session, event, known, model=event.category_model or "claim", version=None,
                confidence=guess.confidence, status="uncertain",
            )  # fmt: skip
            if event.llm_category is None and event.category_status != "validated":
                waiting.append(str(event.id))
        stats["changed" if changed else "kept"] += 1
    if ask_model:
        stats["queued"] = enqueue_tasks(session, "classify", waiting, BATCH)
    return {**stats, "version": classifier.version}


def queue_training_documents(session: Session, limit: int) -> int:
    """Documents to label for training: spread over languages and sources, never one that
    already has a label or that the injection filter flagged."""
    from sqlalchemy import func

    from synoesis.core.models import Document
    from synoesis.enrich.pipeline import eligible
    from synoesis.llm.queue import BATCH, enqueue_tasks

    done = set(session.scalars(select(EventLabel.text_sha256)))
    rank = func.row_number().over(
        partition_by=(Document.language, Document.source_id), order_by=func.md5(Document.title)
    )
    rows: Any = session.scalars(
        eligible(select(Document))
        .where(Document.channel != "api", Document.channel != "bulk")
        .order_by(rank, func.md5(Document.title))
        .limit(limit * 3)
    ).all()
    picked: list[str] = []
    for document in rows:
        if (
            len(picked) < limit
            and text_sha(label_text(document.title, document.summary)) not in done
        ):
            picked.append(str(document.id))
    return enqueue_tasks(session, "label", picked, BATCH)

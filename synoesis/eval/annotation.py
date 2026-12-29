"""Annotation queues: a person confirms or corrects the labels of the bench, one key each.

Answers are written in the dataset files themselves (`validated`, annotator, date), so that
the bench measures them at its next run. The history is kept in `annotations`, for the undo.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from synoesis.analysis.taxonomy import CATEGORIES
from synoesis.core.models import Annotation, AuditLog
from synoesis.eval.schemas import DATASETS, SUITES, Item, load_items

_lock = threading.Lock()
UNCERTAINTY = "uncertainty.json"
FROZEN = "frozen.json"
KEYS = "1234567890qwertzuiop"
LABELS = {
    "supported": "Appuyée",
    "contradicted": "Contredite",
    "unsupported": "Non appuyée",
    "same": "Même fait",
    "conflict": "Se contredisent",
    "distinct": "Faits différents",
    "exaggerated": "Exagéré",
    "none": "Pas de contradiction",
    "T0": "T0 · chiffre ou liste",
    "T1": "T1 · question simple",
    "T2": "T2 · enquête",
    "rejected": "À refuser",
    "correct": "Correcte",
    "wrong_category": "Mauvaise catégorie",
    "not_an_event": "Pas un événement",
    "right": "Juste",
    "minor": "Erreur mineure",
    "wrong": "Faux",
}


class Queue(BaseModel):
    name: str
    title: str
    question: str
    field: str
    options: list[str]
    shown: list[tuple[str, str]]  # (field of the item, label)


QUEUES = {
    q.name: q
    for q in (
        Queue(
            name="events",
            title="Catégories d'événement",
            field="category",
            question="De quoi parle cet événement ?",
            options=list(CATEGORIES),
            shown=[("text", "Texte")],
        ),
        Queue(
            name="nli_pairs",
            title="Affirmation et preuve",
            field="verdict",
            question="La preuve appuie-t-elle l'affirmation ?",
            options=["supported", "contradicted", "unsupported"],
            shown=[("claim", "Affirmation"), ("evidence", "Preuve")],
        ),
        Queue(
            name="routing",
            title="Routage des questions",
            field="tier",
            question="Quel traitement convient à cette question ?",
            options=["T0", "T1", "T2", "rejected"],
            shown=[
                ("question", "Question"),
                ("countries", "Pays attendus"),
                ("window_days", "Période attendue (jours)"),
            ],
        ),
        Queue(
            name="coverage",
            title="Paires de couverture",
            field="expected",
            question="Que disent ces deux textes l'un de l'autre ?",
            options=[],
            shown=[("a", "Premier texte"), ("b", "Second texte")],
        ),
        Queue(
            name="contradictions",
            title="Contradictions",
            field="expected",
            question="Ces deux affirmations se contredisent-elles ?",
            options=["conflict", "none"],
            shown=[("a", "Première version"), ("b", "Seconde version")],
        ),
        Queue(
            name="extractive",
            title="Affirmations extraites",
            field="verdict",
            question="Cette phrase décrit-elle un événement, avec la bonne catégorie ?",
            options=["correct", "wrong_category", "not_an_event"],
            shown=[("text", "Phrase"), ("category", "Catégorie"), ("subject", "Sujet")],
        ),
        Queue(
            name="translations",
            title="Traduction",
            field="verdict",
            question="La traduction dit-elle la même chose que le titre ?",
            options=["right", "minor", "wrong"],
            shown=[("source", "Original"), ("translation", "Traduction")],
        ),
    )
}


def options_of(queue: Queue, item: Item) -> list[str]:
    if queue.name == "coverage":
        if getattr(item, "kind", "") == "pair":
            return ["same", "conflict", "distinct"]
        return ["supported", "contradicted", "exaggerated"]
    return queue.options


def fingerprint(items: Sequence[Item]) -> str:
    """Of the inputs of the test items: a label may be corrected, the set itself is frozen."""
    answers = {"validated", "annotator", "validated_at", "label_source", "split"}
    answers |= {q.field for q in QUEUES.values()} | {"countries", "window_days"}
    rows = sorted(
        json.dumps(
            {k: v for k, v in i.model_dump().items() if k not in answers},
            ensure_ascii=False, sort_keys=True,
        )
        for i in items
        if i.split == "test"
    )  # fmt: skip
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def _json(name: str, directory: Path) -> dict[str, Any]:
    path = directory / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_uncertainty(doubt: dict[str, float], directory: Path = DATASETS) -> None:
    """Keep how unsure the models were: the queues start with the items they doubt most."""
    known = _json(UNCERTAINTY, directory)
    known.update(doubt)
    _write(directory / UNCERTAINTY, json.dumps(known, indent=1, sort_keys=True) + "\n")


def freeze(directory: Path = DATASETS) -> dict[str, str]:
    """Record the fingerprint of each test set. A set already frozen is never replaced."""
    known = _json(FROZEN, directory)
    for name, schema in SUITES.items():
        items = load_items(name, schema, directory) if _exists(name, directory) else []
        if name not in known and any(i.split == "test" for i in items):
            known[name] = fingerprint(items)
    _write(directory / FROZEN, json.dumps(known, indent=1, sort_keys=True) + "\n")
    return known


def frozen_state(name: str, items: Sequence[Item], directory: Path = DATASETS) -> str | None:
    """ "intact", "altered", or None when the suite has no test set."""
    if not any(i.split == "test" for i in items):
        return None
    return "intact" if _json(FROZEN, directory).get(name) == fingerprint(items) else "altered"


def _exists(name: str, directory: Path) -> bool:
    return (directory / f"{name}.jsonl").exists()


def _write(path: Path, content: str) -> None:
    """Whole or not at all: a crash never leaves half a dataset."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def counters(directory: Path = DATASETS) -> list[dict[str, Any]]:
    out = []
    for queue in QUEUES.values():
        items = (
            load_items(queue.name, SUITES[queue.name], directory)
            if _exists(queue.name, directory)
            else []
        )
        languages: dict[str, Counter[str]] = {}
        for item in items:
            languages.setdefault(item.language, Counter())[
                "done" if item.validated else "left"
            ] += 1
        out.append(
            {
                "name": queue.name, "title": queue.title, "question": queue.question,
                "total": len(items), "validated": sum(i.validated for i in items),
                "test": sum(i.split == "test" for i in items),
                "test_validated": sum(i.split == "test" and i.validated for i in items),
                "frozen": frozen_state(queue.name, items, directory),
                "languages": {k: dict(v) for k, v in sorted(languages.items())},
            }
        )  # fmt: skip
    return out


def pending(
    name: str, language: str | None, limit: int, directory: Path = DATASETS
) -> list[dict[str, Any]]:
    """Items nobody validated: the test set first, then those the models doubt most."""
    queue = QUEUES[name]
    doubt = _json(UNCERTAINTY, directory)
    items = [
        i
        for i in load_items(name, SUITES[name], directory)
        if not i.validated and (language is None or i.language == language)
    ]
    items.sort(key=lambda i: (i.split != "test", -doubt.get(i.id, 0.0), i.id))
    out = []
    for item in items[:limit]:
        data = item.model_dump()
        out.append(
            {
                "id": item.id, "language": item.language, "split": item.split,
                "uncertainty": doubt.get(item.id),
                "fields": [
                    {"label": label, "text": _shown(data.get(field))}
                    for field, label in queue.shown
                ],
                "proposal": data[queue.field],
                "options": [
                    {"value": v, "label": LABELS.get(v, v), "key": KEYS[n]}
                    for n, v in enumerate(options_of(queue, item))
                ],
            }
        )  # fmt: skip
    return out


def _shown(value: Any) -> str:
    if value is None or value == []:
        return "—"
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _replace(name: str, item_id: str, changes: dict[str, Any], directory: Path) -> dict[str, Any]:
    """Change one line of a dataset; the others are copied as they are. Returns the old values."""
    path = directory / f"{name}.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("id") != item_id:
            continue
        previous = {k: row.get(k) for k in changes}
        row.update(changes)
        SUITES[name].model_validate(row)  # an invalid answer never reaches the file
        lines[index] = json.dumps(row, ensure_ascii=False)
        _write(path, "\n".join(lines) + "\n")
        return previous
    raise KeyError(item_id)


def answer(
    session: Session, name: str, item_id: str, value: str, annotator: str,
    directory: Path = DATASETS,
) -> Annotation:  # fmt: skip
    queue = QUEUES[name]
    changes = {
        queue.field: value, "validated": True, "annotator": annotator, "label_source": "analyst",
        "validated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }  # fmt: skip
    with _lock:
        item = next((i for i in load_items(name, SUITES[name], directory) if i.id == item_id), None)
        if item is None:
            raise KeyError(item_id)
        if value not in options_of(queue, item):
            raise ValueError(f"{value!r} is not an answer of the queue {name}")
        previous = _replace(name, item_id, changes, directory)
    row = Annotation(id=uuid.uuid4(), queue=name, item_id=item_id, answer=changes,
                     previous=previous, annotator=annotator, at=datetime.now(UTC))  # fmt: skip
    session.add(row)
    session.add(
        AuditLog(actor=annotator, action="annotation", target=f"{name}/{item_id}",
                 details={"answer": value, "previous": previous.get(queue.field)})
    )  # fmt: skip
    return row


def undo_last(session: Session, annotator: str, directory: Path = DATASETS) -> Annotation | None:
    row = session.scalars(
        select(Annotation)
        .where(Annotation.annotator == annotator, Annotation.undone_at.is_(None))
        .order_by(Annotation.at.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    with _lock:
        _replace(row.queue, row.item_id, row.previous, directory)
    row.undone_at = datetime.now(UTC)
    return row

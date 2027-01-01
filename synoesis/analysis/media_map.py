"""How each source covers the news: which subjects it chooses, under which angle, in which tone.

A position is relative to the other sources collected here. It is not a political leaning, and
no such label is given. The groups compared come from the registry (country, ownership, named
sources), never from a model."""

from __future__ import annotations

import hashlib
import uuid
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from synoesis.analysis.reading import tone_of
from synoesis.core.models import Claim, Document, Entity, EvalRun, Mention, Source
from synoesis.processing.translation import lookup

SUITE = "media-map"  # kept with the other measured results, one row per run
WINDOW = timedelta(days=30)
VECTORS = Path("var/cache/title-vectors.npz")
MIN_DOCUMENTS, MIN_SOURCES = 15, 20
MIN_TONE = 5  # sentences with a tone word before a tone is given
NOTE = (
    "Position relative aux autres sources collectées ici, d'après les sujets et les angles "
    "choisis sur 30 jours. Ce n'est pas une orientation politique."
)
# The five frames of Semetko and Valkenburg (2000), plus security, frequent in this corpus.
FRAMES: dict[str, tuple[str, list[str]]] = {
    "conflict": ("Affrontement politique", [
        "The government and the opposition trade accusations.",
        "Two countries clash in a dispute and criticise each other."]),
    "human": ("Conséquences humaines", [
        "Families mourn the victims and tell their story.",
        "Displaced civilians lack food, water and shelter."]),
    "responsibility": ("Responsabilité et solutions", [
        "An investigation blames the authorities for failing to act.",
        "The ministry announces measures to solve the problem."]),
    "economic": ("Conséquences économiques", [
        "Prices rise and companies lose money.",
        "The market, trade and investment are affected by the decision."]),
    "morality": ("Valeurs et droit", [
        "Rights groups denounce a violation of human rights and of the law.",
        "Religious leaders call for respect of moral values."]),
    "security": ("Sécurité et opérations", [
        "The army launches strikes and soldiers advance.",
        "Police arrest suspects after an armed attack."]),
}  # fmt: skip
WEST = ("FR", "GB", "DE", "ES", "IT", "BE", "NL", "CH", "IE", "PT", "AT")
EAST = ("PL", "UA", "RO", "CZ", "HU", "BG", "SK", "EE", "LT", "LV")
EXILE = ("meduza-ru", "novaya-europe-ru", "moscowtimes-ru")
NORTH_KOREA = ("dailynk-ko", "rfa-ko", "yonhap-nk-ko")

Rule = Callable[[Source], bool]
COMPARISONS: dict[str, tuple[str, dict[str, Rule]]] = {
    "chinese": (
        "Chine, Hong Kong, Taïwan",
        {
            "Chine": lambda s: s.country == "CN",
            "Hong Kong": lambda s: s.country == "HK",
            "Taïwan": lambda s: s.country == "TW",
        },
    ),
    "korea": (
        "Presse sud-coréenne et sources sur la Corée du Nord",
        {
            "Presse sud-coréenne": lambda s: s.country == "KR" and s.id not in NORTH_KOREA,
            "Sources sur la Corée du Nord": lambda s: s.id in NORTH_KOREA,
        },
    ),
    "russia": (
        "Médias d'État russes et médias en exil",
        {
            "Médias d'État": lambda s: s.country == "RU" and s.ownership == "state_controlled",
            "Autres médias en Russie": lambda s: (
                s.country == "RU" and s.ownership != "state_controlled"
            ),
            "Médias en exil": lambda s: s.id in EXILE,
        },
    ),
    "europe": (
        "Europe de l'Ouest et de l'Est",
        {
            "Europe de l'Ouest": lambda s: s.country in WEST,
            "Europe de l'Est": lambda s: s.country in EAST and s.id not in EXILE,
        },
    ),
}


def unit(vectors: Any) -> np.ndarray:
    matrix = np.asarray(vectors, dtype=np.float32)
    return matrix / (np.linalg.norm(matrix, axis=-1, keepdims=True) + 1e-9)


def frame_vectors(embed: Callable[[list[str]], list[list[float]]]) -> np.ndarray:
    return unit([unit(embed(examples)).mean(axis=0) for _, examples in FRAMES.values()])


def frames_of(vectors: np.ndarray, frames: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """Closest frame of each text. The mean of the corpus is removed first: what every text
    shares would otherwise decide."""
    return np.argmax(unit(vectors - centre) @ unit(frames - centre).T, axis=1)


def shares(counts: Counter[str], keys: Sequence[str]) -> list[float]:
    total = sum(counts.values())
    return [counts[k] / total for k in keys] if total else [0.0] * len(keys)


def project(rows: np.ndarray) -> tuple[np.ndarray, list[float]]:
    """Two first principal components of square-rooted shares (Hellinger distance)."""
    centred = np.sqrt(rows) - np.sqrt(rows).mean(axis=0)
    left, values, _ = np.linalg.svd(centred, full_matrices=False)
    total = float((values**2).sum()) or 1.0
    # The sign of a component is arbitrary: fix it, or the map flips between two runs.
    for axis in range(min(2, left.shape[1])):
        if left[np.argmax(np.abs(left[:, axis])), axis] < 0:
            left[:, axis] *= -1
    return left[:, :2] * values[:2], [round(float(v**2) / total, 3) for v in values[:2]]


def profiles(
    sources: dict[str, Source],
    texts: Sequence[tuple[str, str, str]],
    vectors: np.ndarray,
    categories: Sequence[str],
    frames: np.ndarray,
    actors: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """One profile per source. `texts`: (document id, source id, text a tone can be read in)."""
    names = list(FRAMES)
    closest = frames_of(vectors, frames, vectors.mean(axis=0))
    by_source: dict[str, list[int]] = defaultdict(list)
    for i, (_, source, _) in enumerate(texts):
        by_source[source].append(i)
    out = []
    for source, rows in by_source.items():
        heard: dict[str, list[float]] = defaultdict(list)
        for i in rows:
            document, _, readable = texts[i]
            if not readable:
                continue
            tone = tone_of(readable)
            if tone.score:
                for actor in actors.get(document, ()):
                    heard[actor].append(tone.score)
        row = sources[source]
        out.append(
            {
                "id": source, "name": row.name, "country": row.country, "language": row.language,
                "ownership": row.ownership, "documents": len(rows),
                "categories": dict(Counter(categories[i] for i in rows)),
                "frames": dict(Counter(names[closest[i]] for i in rows)),
                "tones": {a: {"tone": round(sum(v) / len(v), 2), "documents": len(v)}
                          for a, v in heard.items() if len(v) >= MIN_TONE},
                "x": None, "y": None,
            }
        )  # fmt: skip
    return sorted(out, key=lambda p: -p["documents"])


def place(rows: list[dict[str, Any]]) -> list[float] | None:
    """Give a position to the sources read enough. None: too few of them for a map."""
    kept = [r for r in rows if r["documents"] >= MIN_DOCUMENTS]
    if len(kept) < MIN_SOURCES:
        return None
    subjects = sorted({c for r in kept for c in r["categories"]})
    table = np.array(
        [
            shares(Counter(r["categories"]), subjects) + shares(Counter(r["frames"]), list(FRAMES))
            for r in kept
        ]
    )
    points, explained = project(table)
    for row, (x, y) in zip(kept, points, strict=True):
        row["x"], row["y"] = round(float(x), 4), round(float(y), 4)
    return explained


def compare_groups(rows: Sequence[dict[str, Any]], sources: dict[str, Source]) -> list[dict]:
    out = []
    for key, (label, groups) in COMPARISONS.items():
        table = []
        for name, rule in groups.items():
            mine = [r for r in rows if r["id"] in sources and rule(sources[r["id"]])]
            categories: Counter[str] = Counter()
            frames: Counter[str] = Counter()
            for row in mine:
                categories.update(row["categories"])
                frames.update(row["frames"])
            table.append(
                {
                    "name": name, "sources": [r["name"] for r in mine],
                    "documents": sum(r["documents"] for r in mine),
                    "categories": dict(categories), "frames": dict(frames),
                }
            )  # fmt: skip
        out.append({"key": key, "label": label, "groups": table})
    return out


class _Known:
    """Gives the classifier the vectors already computed: half of the time of a run."""

    def __init__(self, embedder: Any, texts: list[str], vectors: np.ndarray) -> None:
        self.model_name, self._inner = embedder.model_name, embedder
        self._vectors = dict(zip(texts, vectors.tolist(), strict=True))

    def embed(self, texts: list[str]) -> list[list[float]]:
        if missing := [t for t in texts if t not in self._vectors]:
            self._vectors.update(zip(missing, self._inner.embed(missing), strict=True))
        return [self._vectors[t] for t in texts]


def remembered(embedder: Any, texts: list[str], path: Path = VECTORS) -> np.ndarray:
    """Vectors of the titles of the month, kept from one run to the next: only the new ones go
    through the model. Reading them all again held it for a quarter of an hour, every six hours."""
    names = [hashlib.sha1(f"{embedder.model_name}|{t}".encode()).hexdigest() for t in texts]
    known: dict[str, np.ndarray] = {}
    try:
        with np.load(path, allow_pickle=False) as kept:
            known = dict(zip(kept["names"].tolist(), kept["vectors"], strict=True))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        pass  # first run, or a file cut short: everything is computed again
    missing = {n: t for n, t in zip(names, texts, strict=True) if n not in known}
    path.parent.mkdir(parents=True, exist_ok=True)
    todo = list(missing)
    for start in range(0, len(todo), 1024):  # what is done is kept, even if the rest is cut
        part = todo[start : start + 1024]
        found = embedder.embed([missing[n] for n in part])
        known |= {n: np.asarray(v, np.float32) for n, v in zip(part, found, strict=True)}
        used = [n for n in dict.fromkeys(names) if n in known]
        draft = path.with_suffix(".part.npz")
        np.savez(draft, names=np.array(used), vectors=np.stack([known[n] for n in used]))
        draft.replace(path)
    return np.stack([known[n] for n in names])


def compute(session: Session, embedder: Any, now: datetime | None = None) -> dict[str, Any]:
    from synoesis.analysis.classifier import active_classifier, label_text

    now = now or datetime.now(UTC)
    rows = session.scalars(
        select(Document).where(
            Document.published_at >= now - WINDOW, Document.published_at <= now,
            Document.duplicate_of.is_(None), Document.injection_suspected.is_(False),
            Document.channel.not_in(("bluesky", "telegram", "bulk", "api")),
        )
    ).all()  # fmt: skip
    sources = {s.id: s for s in session.scalars(select(Source))}
    classifier = active_classifier(session, embedder.model_name)
    if not rows or classifier is None:
        return {"skipped": "no document or no local classifier"}
    texts = [label_text(d.title, d.summary) for d in rows]
    vectors = unit(remembered(embedder, texts))
    known = _Known(embedder, texts, vectors)
    categories = [g.category for g in classifier.predict(texts, known)]
    english = lookup(session, [d.title for d in rows], "en")
    readable = [
        (
            str(d.id),
            d.source_id,
            text
            if (d.language or "") in ("fr", "en")
            else english[d.title].text
            if d.title in english and english[d.title].status == "ok"
            else "",
        )
        for d, text in zip(rows, texts, strict=True)
    ]
    named: dict[str, set[str]] = defaultdict(set)
    volume: Counter[str] = Counter()
    for document, name in session.execute(
        select(Mention.document_id, Entity.name)
        .join(Entity, Entity.id == Mention.entity_id)
        .where(Entity.entity_type.in_(("person", "organization", "armed_group", "country")))
        .distinct()
    ).tuples():
        named[str(document)].add(name)
        volume[name] += 1
    top = {name for name, _ in volume.most_common(12)}
    actors = {doc: sorted(names & top) for doc, names in named.items()}
    frames = frame_vectors(embedder.embed)
    table = profiles(sources, readable, vectors, categories, frames, actors)
    explained = place(table)
    report = {
        "computed_at": now.isoformat(), "documents": len(rows), "note": NOTE,
        "explained": explained, "sources": table, "comparisons": compare_groups(table, sources),
        "frames": {k: label for k, (label, _) in FRAMES.items()},
        "vectors": np.round(frames, 5).tolist(),
        "centre": np.round(vectors.mean(axis=0), 5).tolist(),
    }  # fmt: skip
    session.execute(delete(EvalRun).where(EvalRun.suite == SUITE, EvalRun.at < now - WINDOW))
    session.add(EvalRun(tag=SUITE, suite=SUITE, metrics=report, items=len(rows),
                        model=embedder.model_name))  # fmt: skip
    return {"documents": len(rows), "sources": len(table),
            "placed": sum(r["x"] is not None for r in table)}  # fmt: skip


def framing_by_day(
    session: Session, event_id: uuid.UUID, report: dict[str, Any]
) -> list[dict[str, Any]]:
    """Frames of the statements about one event, day by day, by date of publication."""
    rows = session.execute(
        select(Claim.embedding, Document.published_at, Document.source_id)
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.event_id == event_id, Claim.embedding.is_not(None))
    ).tuples()
    kept = [(v, at, s) for v, at, s in rows if at is not None and v is not None]
    if not kept:
        return []
    names = list(FRAMES)
    found = frames_of(
        unit([v for v, _, _ in kept]), np.array(report["vectors"]), np.array(report["centre"])
    )
    days: dict[str, Counter[str]] = defaultdict(Counter)
    heard: dict[str, set[str]] = defaultdict(set)
    for (_, at, source), frame in zip(kept, found, strict=True):
        days[f"{at:%Y-%m-%d}"][names[frame]] += 1
        heard[f"{at:%Y-%m-%d}"].add(source)
    return [
        {"day": day, "statements": sum(c.values()), "sources": len(heard[day]), "frames": dict(c)}
        for day, c in sorted(days.items())
    ]


def load(session: Session) -> dict[str, Any] | None:
    """Last measure, None when it never ran."""
    return session.scalar(
        select(EvalRun.metrics).where(EvalRun.suite == SUITE).order_by(EvalRun.at.desc()).limit(1)
    )

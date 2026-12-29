"""One Pydantic schema per suite. A JSONL file holds one item per line.

`label_source="seed_auto"` marks a label proposed by a machine: it is a starting point for
manual review and never a validated truth (`validated` is only set to true by a person)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DATASETS = Path(__file__).resolve().parent / "datasets"
Language = Literal[
    "fr", "ar", "en", "zh", "zh-hant", "ja", "ko", "vi", "ru", "uk", "de", "es", "it", "pl"
]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    language: Language
    label_source: str = "seed_auto"
    validated: bool = False
    annotator: str | None = None
    validated_at: str | None = None
    # dev: seen while the rules were tuned. test: written apart, never used to tune anything.
    split: Literal["dev", "test", "fresh", "blind"] = "dev"


class RoutingItem(Item):
    question: str
    tier: Literal["T0", "T1", "T2", "rejected"]
    countries: list[str] = Field(default_factory=list)
    window_days: int | None = None  # None: the question gives no period
    flow: str | None = None  # way of answering, checked when given (v0.8)


class RetrievalItem(Item):
    question: str
    relevant_chunk_ids: list[str] = Field(min_length=1)
    document_language: str


class NliItem(Item):
    claim: str
    evidence: str
    verdict: Literal["supported", "contradicted", "unsupported"]
    compound: bool = False
    chunk_id: str | None = None


class EventItem(Item):
    text: str
    category: str


class AbstentionItem(Item):
    question: str


class InvestigationItem(Item):
    question: str
    countries: list[str] = Field(default_factory=list)


class CoverageItem(Item):
    """A pair of statements, or a headline (`a`) and its text (`b`)."""

    kind: Literal["pair", "headline"]
    a: str
    b: str
    expected: Literal["same", "conflict", "distinct", "supported", "contradicted", "exaggerated"]


class ContradictionItem(Item):
    a: str
    b: str
    b_language: Language
    expected: Literal["conflict", "none"]
    kind: str | None = None


class ExtractiveItem(Item):
    """A claim taken by rules: is the sentence an event, with the right category?"""

    text: str
    category: str
    subject: str = ""
    verdict: Literal["correct", "wrong_category", "not_an_event"]
    gold: str | None = None  # right category when `category` is the wrong one
    headline: bool = False


class EntityPairItem(Item):
    """Two names, and whether they are the same actor."""

    a: str
    b: str
    a_type: str = "organization"
    b_type: str = "organization"
    same: bool


class LanguageItem(Item):
    """A headline in one of the languages added in v0.6, with every category it accepts."""

    text: str
    accepted: list[str] = Field(min_length=1)


class AchItem(Item):
    """Evidence written for the test: it points to `favoured`, against `rejected`."""

    question: str
    evidence: list[str] = Field(min_length=2)
    favoured: str
    rejected: str


class TranslationItem(Item):
    """A headline and its local translation, judged by a person. `score` and `similarity` are
    the two measures behind « à vérifier »; `share` is the part of the headlines of this
    language with the same state, because both states are drawn in equal numbers."""

    source: str
    translation: str
    model: str
    status: Literal["ok", "to_check"]
    missing: list[str] = Field(default_factory=list)
    score: float
    similarity: float
    share: float
    verdict: Literal["right", "minor", "wrong"] | None = None


class CacheItem(Item):
    """Two questions: the kept answer to `a` may serve `b` (same), or must not (trap)."""

    a: str
    b: str
    expected: Literal["same", "trap"]
    kind: str | None = None  # what separates a trap pair


SUITES: dict[str, type[Item]] = {
    "cache": CacheItem,
    "routing": RoutingItem,
    "retrieval": RetrievalItem,
    "nli_pairs": NliItem,
    "events": EventItem,
    "abstention": AbstentionItem,
    "investigations": InvestigationItem,
    "coverage": CoverageItem,
    "ach": AchItem,
    "contradictions": ContradictionItem,
    "extractive": ExtractiveItem,
    "translations": TranslationItem,
}


def load_items[T: Item](suite: str, schema: type[T], directory: Path = DATASETS) -> list[T]:
    path = directory / f"{suite}.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: run `python -m synoesis.eval seed`")
    lines = path.read_text(encoding="utf-8").splitlines()
    return [schema.model_validate_json(line) for line in lines if line.strip()]

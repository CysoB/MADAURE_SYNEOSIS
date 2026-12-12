"""Test doubles for the LLM.

`FakeQAProvider` (LLM_PROVIDER=fake) works offline from the provided context: QA answers
quote chunk titles, claim extraction quotes the first sentence of each chunk. Everything
it produces is labelled as simulated (`model="fake"`). `ScriptedProvider` returns whatever
a test script builds, to inject hostile or invalid outputs.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterator
from typing import Any

from pydantic import BaseModel

from synoesis.llm.budgets import Budget
from synoesis.llm.provider import LLMResult, ModelTier
from synoesis.llm.usage import UsageRecord, UsageRecorder

_CHUNK = re.compile(r'<chunk id="([0-9a-f-]{36})"[^>]*title="([^"]*)"')
_CHUNK_BODY = re.compile(r'<chunk id="([^"]+)"[^>]*>\n(.*?)\n</chunk>', re.S)
_SENTENCE = re.compile(r"(.+?[.!?。])(\s|$)", re.S)
_CATEGORY_HINTS: list[tuple[str, str]] = [
    (
        r"séisme|earthquake|tremblement|地震|flood|inondation|cyclone|typhoon|wildfire|incendie|"
        r"volcan|tsunami|storm|tempête",
        "natural_disaster",
    ),
    (r"manifest|protest|grève|strike|rassemblement|デモ", "protest"),
    (
        r"attaque|attack|frappe|strike on|bomb|explosion|tué|killed|armed|armée|military|"
        r"militaire|drone|missile",
        "political_violence",
    ),
    (r"ministre|minister|sommet|summit|ambassad|diplomat|accord|treaty|visite|talks", "diplomacy"),
    (r"économ|econom|inflation|marché|market|bourse|trade|commerce|prix|price|budget", "economy"),
    (r"cyber|hack|ransomware|piratage", "cyber"),
    (r"santé|health|épidémie|epidemic|virus|hôpital|hospital|vaccin", "health"),
]


def guess_category(text: str) -> str:
    for pattern, category in _CATEGORY_HINTS:
        if re.search(pattern, text, re.I):
            return category
    return "other"


def _fake_answer(user: str) -> dict[str, Any]:
    chunks = _CHUNK.findall(user)[:3]
    return {
        "answer": "[Réponse simulée - LLM_PROVIDER=fake] Les sources fournies rapportent : "
        + " ; ".join(title for _, title in chunks)
        if chunks
        else "Aucune information.",
        "claims": [
            {"text": title, "chunk_ids": [cid], "epistemic_status": "reported_claim"}
            for cid, title in chunks
        ],
        "missing_information": "Réponse simulée sans LLM : synthèse non effectuée.",
        "sources": [cid for cid, _ in chunks],
    }


def _fake_extraction(user: str) -> dict[str, Any]:
    claims = []
    for chunk_id, body in _CHUNK_BODY.findall(user):
        text = html.unescape(body).strip()
        match = _SENTENCE.match(text)
        quote = (match.group(1) if match else text.split("\n")[0]).strip()[:300]
        if len(quote) < 15:
            continue
        words = quote.split()
        claims.append(
            {
                "subject": " ".join(words[:3]),
                "predicate": "rapporte",
                "object": None,
                "place": None,
                "time_from": None,
                "time_to": None,
                "quote": quote,
                "chunk_id": chunk_id,
                "category": guess_category(quote),
            }
        )
    return {"claims": claims[:2]}


class FakeQAProvider:
    name = "fake"

    def __init__(self, recorder: UsageRecorder | None = None) -> None:
        self.recorder = recorder

    def _account(self, budget: Budget, purpose: str, user: str) -> tuple[int, int]:
        tokens = (len(user) // 4, 50)
        budget.record(*tokens)
        if self.recorder:
            self.recorder(UsageRecord(self.name, "fake", purpose, *tokens, 0.0, "ok", 0.0))
        return tokens

    def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        tier: ModelTier,
        budget: Budget,
        purpose: str = "qa",
    ) -> LLMResult[T]:
        budget.check()
        payload = _fake_extraction(user) if purpose == "claims" else _fake_answer(user)
        tokens = self._account(budget, purpose, user)
        return LLMResult(schema.model_validate(payload), *tokens, "fake", self.name, 0.0)

    def stream_text(
        self, system: str, user: str, tier: ModelTier, budget: Budget, purpose: str = "qa"
    ) -> Iterator[str]:
        budget.check()
        text = json.dumps(_fake_answer(user), ensure_ascii=False)
        self._account(budget, purpose, user)
        for start in range(0, len(text), 24):
            yield text[start : start + 24]


class ScriptedProvider:
    """Returns whatever `script(system, user)` builds: lets tests inject hostile outputs."""

    name = "scripted"

    def __init__(self, script: Callable[[str, str], dict[str, Any]]) -> None:
        self.script = script
        self.calls: list[tuple[str, str]] = []

    def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        tier: ModelTier,
        budget: Budget,
        purpose: str = "qa",
    ) -> LLMResult[T]:
        budget.check()
        self.calls.append((system, user))
        budget.record(100, 50)
        return LLMResult(
            schema.model_validate(self.script(system, user)), 100, 50, "scripted", self.name, 0.0
        )

    def stream_text(
        self, system: str, user: str, tier: ModelTier, budget: Budget, purpose: str = "qa"
    ) -> Iterator[str]:
        budget.check()
        self.calls.append((system, user))
        budget.record(100, 50)
        text = json.dumps(self.script(system, user), ensure_ascii=False)
        for start in range(0, len(text), 16):
            yield text[start : start + 16]

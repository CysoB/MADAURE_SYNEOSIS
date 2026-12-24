"""No free sentence without a verified assertion behind it.

The reporter's prose is cut into sentences; each one is checked against the assertions the
verifier found `supported`. What none of them carries is removed, what is only partly carried
stays and is marked « non vérifiée ». Runs at the end of an investigation and again before any
export of an older one."""

from __future__ import annotations

import copy
import re
from typing import Literal

from pydantic import BaseModel, Field

from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import Verifier

UNVERIFIED = "non vérifiée"
_SPLIT = re.compile(r"(?<=[.!?؟。])[\"»”)]*\s+(?=[\"«“(]?[^\W\d_a-z]|[-•*]\s|\d+[.)]\s)|\n+")
_WORD = re.compile(r"\w{3,}")


class Sentence(BaseModel):
    text: str
    status: Literal["supported", "unverified"]
    claims: list[int] = Field(default_factory=list)  # indexes of the assertions it rests on


class Grounded(BaseModel):
    sentences: list[Sentence] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(
            s.text if s.status == "supported" else f"{s.text} [{UNVERIFIED}]"
            for s in self.sentences
        )


def split_sentences(text: str) -> list[str]:
    parts = (p.strip().lstrip("-•* ").strip() for p in _SPLIT.split(text or ""))
    return [p for p in parts if _WORD.search(p)]


def ground(text: str, claims: list[T2Claim], verifier: Verifier) -> Grounded:
    """Only `supported` assertions count. A sentence is never upgraded by this pass."""
    # The verdict comes from the text alone here: no second model call, no reliability rule
    # (it was applied to the assertions themselves).
    judge_free = copy.copy(verifier)
    judge_free.judge = None
    proofs = {
        f"claim:{i}": Evidence(id=f"claim:{i}", kind="chunk", text=c.text, tainted=c.tainted)
        for i, c in enumerate(claims)
        if c.verdict == "supported"
    }
    out = Grounded()
    for sentence in split_sentences(text):
        if not proofs:
            out.removed.append(sentence)
            continue
        same = [key for key, e in proofs.items() if _same(sentence, e.text)]
        if same:
            verdict, used = "supported", same
        else:
            draft = T2Claim(text=sentence, evidence_ids=list(proofs), epistemic_status="inference")
            verdict = judge_free.check(draft, proofs).verdict
            used = _closest(sentence, proofs)
        if verdict == "supported":
            out.sentences.append(Sentence(text=sentence, status="supported", claims=_ids(used)))
        elif verdict == "weak":
            out.sentences.append(Sentence(text=sentence, status="unverified", claims=_ids(used)))
        else:
            out.removed.append(sentence)
    return out


def _ids(keys: list[str]) -> list[int]:
    return [int(k.split(":")[1]) for k in keys]


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _same(a: str, b: str) -> bool:
    return " ".join(a.lower().split()).rstrip(".") == " ".join(b.lower().split()).rstrip(".")


def _closest(sentence: str, proofs: dict[str, Evidence]) -> list[str]:
    """Assertions sharing the most words, shown beside the sentence."""
    words = _words(sentence)
    ranked = sorted(((len(words & _words(e.text)), k) for k, e in proofs.items()), reverse=True)
    return [k for n, k in ranked[:2] if n] or [ranked[0][1]]

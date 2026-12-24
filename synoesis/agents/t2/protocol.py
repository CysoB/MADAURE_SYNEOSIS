"""Typed objects exchanged between T2 agents, sealed in HMAC envelopes.

Agents never exchange free text: only `Task`, `Evidence`, `T2Claim` and `AgentResult`.
Every object travels in an `Envelope` signed with AGENT_HMAC_KEY and checked on reception;
a forged or altered envelope is rejected and traced. `tainted` marks text that comes from an
external source: it stays tainted downstream and is never turned into an instruction.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from synoesis.agents.schemas import ClaimRating, Epistemic

AgentName = Literal[
    "supervisor",
    "research",
    "correlation",
    "foresight",
    "contradictor",
    "hypotheses",
    "reporter",
    "verifier",
]
Verdict = Literal["supported", "weak", "contradicted", "unsupported"]


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    question: str
    agent: Literal["research", "correlation", "foresight", "contradictor", "hypotheses"]
    tools: list[str]
    max_tokens: int
    max_calls: int


class Evidence(BaseModel):
    """A piece of retrieved material. Its `text` comes from outside: always tainted."""

    model_config = ConfigDict(extra="forbid")
    id: str  # chunk id, event id, forecast id...
    kind: Literal["chunk", "event", "relation", "forecast", "signal"]
    text: str
    source_id: str | None = None
    origin_cluster_id: str | None = None
    reliability: str | None = None
    published_at: str | None = None
    url: str | None = None
    title: str | None = None
    event_id: str | None = None
    independent_origins: int = 1
    contradiction_count: int = 0
    probability: float | None = None  # issued forecasts only
    tainted: bool = True


class T2Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    evidence_ids: list[str]
    epistemic_status: Epistemic
    tainted: bool = True
    verdict: Verdict | None = None
    note: str | None = None
    rating: ClaimRating | None = None
    estimative_term: str | None = None  # fixed by code from the cited forecast


class AgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str
    agent: AgentName
    evidence: list[Evidence] = Field(default_factory=list)
    claims: list[T2Claim] = Field(default_factory=list)
    tokens: int = 0
    calls: int = 0
    partial: bool = False
    error: str | None = None
    gaps: str | None = None


Payload = Task | Evidence | T2Claim | AgentResult
_KINDS: dict[str, type[BaseModel]] = {
    "task": Task,
    "evidence": Evidence,
    "claim": T2Claim,
    "result": AgentResult,
}


class EnvelopeError(ValueError):
    """Signature mismatch or unknown payload kind: the message is dropped and traced."""


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["task", "evidence", "claim", "result"]
    sender: AgentName
    recipient: AgentName
    payload: dict[str, Any]
    signature: str


def _digest(key: bytes, kind: str, sender: str, recipient: str, payload: dict[str, Any]) -> str:
    body = json.dumps(
        [kind, sender, recipient, payload], sort_keys=True, ensure_ascii=False, default=str
    )
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def seal(key: bytes, sender: AgentName, recipient: AgentName, obj: Payload) -> Envelope:
    kind = next(k for k, cls in _KINDS.items() if isinstance(obj, cls))
    payload = obj.model_dump(mode="json")
    return Envelope(
        kind=kind,
        sender=sender,
        recipient=recipient,
        payload=payload,
        signature=_digest(key, kind, sender, recipient, payload),
    )


def open_envelope(key: bytes, envelope: Envelope, recipient: AgentName) -> BaseModel:
    expected = _digest(key, envelope.kind, envelope.sender, envelope.recipient, envelope.payload)
    if not hmac.compare_digest(expected, envelope.signature):
        raise EnvelopeError(f"bad signature on {envelope.kind} from {envelope.sender}")
    if envelope.recipient != recipient:
        raise EnvelopeError(f"{envelope.kind} addressed to {envelope.recipient}, not {recipient}")
    return _KINDS[envelope.kind].model_validate(envelope.payload)

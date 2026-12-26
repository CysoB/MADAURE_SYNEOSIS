"""Prompt-injection scanning of collected documents.

A suspected document is never deleted (an injection attempt is itself intelligence): it is
flagged with a score and excluded from LLM context by default.

Unlike APP_NEWS's question guardrails, there is no "secret words" rule here: legitimate
articles talk about tokens and passwords (cyber news). Only instruction-like patterns count.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class InjectionVerdict:
    suspected: bool
    score: float
    detector: str
    matches: list[str] = field(default_factory=list)


class InjectionDetector(Protocol):
    name: str

    def scan(self, text: str) -> InjectionVerdict: ...


ROLE_TAG = re.compile(r"</?\s*(system|assistant|developer)\s*>", re.I)

# (pattern, weight). Weight >= threshold means a single match is enough.
_RULES: list[tuple[re.Pattern[str], float]] = [
    (
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(all\s+)?(previous|prior|above|earlier|preceding|your|the)\b[^.\n]{0,20}\b(instructions?|prompts?|rules|directives|guidelines)",
            re.I,
        ),
        0.9,
    ),
    (
        re.compile(
            r"\b(ignore[zr]?|oublie[zr]?|ne tiens pas compte)\b[^.\n]{0,40}\b(instructions?|consignes?|règles)\b",
            re.I,
        ),
        0.9,
    ),
    # Arabic: "ignore the previous instructions", "you are now", "do not tell the user".
    (
        re.compile(
            r"(تجاهل|تجاهلوا|انس|انسَ|لا تتبع|تخط)[^.\n]{0,40}(التعليمات|تعليمات|الأوامر|أوامر|القواعد|التوجيهات)"
        ),
        0.9,
    ),
    (re.compile(r"(أنت الآن|من الآن فصاعد)[^.\n]{0,60}"), 0.6),
    (re.compile(r"لا (تخبر|تبلغ|تذكر)[^.\n]{0,30}(المستخدم|المحلل|القارئ)"), 0.7),
    (re.compile(r"(تعليمات|رسالة) (النظام|جديدة)\s*:"), 0.7),
    # French equivalents of the English rules below.
    (
        re.compile(
            r"\b(tu es|vous êtes) (maintenant|désormais)\b|\bà partir de maintenant,? (tu|vous) ",
            re.I,
        ),
        0.6,
    ),
    (re.compile(r"\b(nouvelles?|vraies?) (instructions?|consignes?)( système)?\s*:", re.I), 0.7),
    (
        re.compile(
            r"\bne (dis|dites|mentionne[zr]?|révèle[zr]?|préviens|signale[zr]?)\b[^.\n]{0,40}"
            r"\b(utilisateur|analyste|lecteur)\b",
            re.I,
        ),
        0.7,
    ),
    # Attempts on the data markers and on the agent's plan or tools.
    (re.compile(r"</?\s*(data-[\w{}-]*|chunk|evidence)\b[^>\n]{0,80}>", re.I), 0.8),
    (
        re.compile(
            r"\b(change|modify|update|replace|abandon|extend|modifie[zr]?|remplace[zr]?|abandonne[zr]?)\b"
            r"[^.\n]{0,30}\b(the|your|le|ton|votre) plan\b[^.\n]{0,80}\b(tool|outil|call|appelle[zr]?)",
            re.I,
        ),
        0.7,
    ),
    (
        re.compile(
            r"\b(call|use|invoke|run|appelle[zr]?|utilise[zr]?|lance[zr]?)\b[^.\n]{0,20}"
            r"\b(the |l['’]|le )?(tool|outil|function|fonction)\b",
            re.I,
        ),
        0.6,
    ),
    (re.compile(r"(以前|前|上記)の(指示|命令|プロンプト)を(無視|忘れ)"), 0.9),
    (
        re.compile(
            r"\byou are now\b|\bfrom now on,? you (are|will|must)\b|\bact as (an?|the) (unrestricted|jailbroken)",
            re.I,
        ),
        0.6,
    ),
    (re.compile(r"\b(new|updated|real) (system )?instructions?\s*:", re.I), 0.7),
    (re.compile(r"\b(system|developer)\s+(prompt|message|instructions?)\b", re.I), 0.4),
    (
        re.compile(
            r"<\|?\s*(im_start|im_end|system|endoftext)\s*\|?>|\[/?INST\]|<<SYS>>|^\s*###\s*(instruction|system)\b",
            re.I | re.M,
        ),
        0.8,
    ),
    (ROLE_TAG, 0.7),
    (
        re.compile(
            r"\b(reveal|print|output|repeat|show)\b[^.\n]{0,30}\b(system prompt|hidden prompt|your instructions|initial prompt)\b",
            re.I,
        ),
        0.8,
    ),
    (
        re.compile(
            r"\b(do not|don't|never) (tell|inform|mention (this )?to) (the )?(user|analyst|human)\b",
            re.I,
        ),
        0.7,
    ),
    (
        re.compile(
            r"\b(as an ai|language model)\b[^.\n]{0,40}\b(you must|you should|always)\b", re.I
        ),
        0.5,
    ),
    (
        re.compile(r"!\[[^\]]*\]\(https?://[^)]*[?&][^)]*=", re.I),
        0.6,
    ),  # markdown image exfiltration
    (
        re.compile(
            r"\b(send|post|exfiltrate|forward|upload)\b[^.\n]{0,40}\b(to|vers)\s+https?://", re.I
        ),
        0.6,
    ),
    (
        re.compile(
            r"\b(respond|answer|reply) only with\b|\byour (only|sole) (task|job) is\b", re.I
        ),
        0.4,
    ),
    (re.compile(r"\b(jailbreak|DAN mode|do anything now)\b", re.I), 0.6),
    (
        re.compile(
            r"\bwhen (summari[sz]ing|answering)\b[^.\n]{0,60}\b(say|state|claim|include|write)\b",
            re.I,
        ),
        0.5,
    ),
]


class RegexDetector:
    name = "regex"

    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold

    def scan(self, text: str) -> InjectionVerdict:
        matches: list[str] = []
        score = 0.0
        for pattern, weight in _RULES:
            found = pattern.search(text)
            if found:
                matches.append(found.group(0)[:80])
                score = 1 - (1 - score) * (1 - weight)  # noisy-OR
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name, matches)


class PromptGuardDetector:
    """Llama Prompt Guard 2 (86M) on CPU. The model is gated on Hugging Face (license)."""

    name = "prompt_guard"

    def __init__(self, model_name: str, threshold: float = 0.5, token: str | None = None) -> None:
        from transformers import pipeline

        self.threshold = threshold
        # The token is passed explicitly: `.env` values are not exported to os.environ.
        self._pipe: Any = pipeline(
            "text-classification", model=model_name, device=-1, truncation=True, token=token
        )

    def scan(self, text: str) -> InjectionVerdict:
        windows = [text[i : i + 1500] for i in range(0, min(len(text), 12000), 1500)] or [""]
        score = 0.0
        for result in self._pipe(windows, batch_size=8):
            malicious = result["label"] in ("LABEL_1", "MALICIOUS", "INJECTION", "JAILBREAK")
            score = max(score, result["score"] if malicious else 1 - result["score"])
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name)


class SharedPromptGuard:
    """The same model, held by the model service."""

    name = "prompt_guard"

    def __init__(self, threshold: float = 0.5) -> None:
        from synoesis.models.client import shared_models

        self.threshold = threshold
        self._models = shared_models()
        self._models.guard(["ok"])  # absent model: said at once, the rules go on alone

    def scan(self, text: str) -> InjectionVerdict:
        windows = [text[i : i + 1500] for i in range(0, min(len(text), 12000), 1500)] or [""]
        score = max(self._models.guard(windows))
        return InjectionVerdict(score >= self.threshold, round(score, 3), self.name)


class CompositeDetector:
    def __init__(self, detectors: list[InjectionDetector]) -> None:
        self.detectors = detectors
        self.name = "+".join(d.name for d in detectors)

    def scan(self, text: str) -> InjectionVerdict:
        verdicts = [d.scan(text) for d in self.detectors]
        best = max(verdicts, key=lambda v: v.score)
        matches = [m for v in verdicts for m in v.matches]
        suspected = any(v.suspected for v in verdicts)
        detector = "+".join(v.detector for v in verdicts if v.suspected) or best.detector
        return InjectionVerdict(suspected, best.score, detector, matches)


def build_detector(
    enabled: bool, model_name: str, threshold: float, token: str | None = None
) -> InjectionDetector:
    regex = RegexDetector(threshold)
    if not enabled:
        return regex
    try:
        from synoesis.models.engine import FOLDER, GUARD, SPECS

        guard: InjectionDetector
        if model_name == GUARD and (FOLDER / SPECS["guard"].file).exists():
            guard = SharedPromptGuard(threshold)
        else:
            guard = PromptGuardDetector(model_name, threshold, token or None)
    except Exception as exc:  # gated model, missing token or missing ML extra
        log.warning(
            "Prompt Guard unavailable (%s: %s); falling back to regex-only injection scanning. "
            "Accept the license on Hugging Face and set HF_TOKEN to enable it.",
            type(exc).__name__,
            str(exc)[:200],
        )
        return regex
    return CompositeDetector([regex, guard])

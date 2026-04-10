"""
Minimal AI guardrails for the APP_NEWS RAG agent.

Goal: reduce prompt-injection risk and abuse (very long inputs, secrets exfiltration,
or attempts to override system instructions).

This is intentionally dependency-free (stdlib only) so it can be reused in Streamlit
and the agent module without extra installs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class GuardrailsResult:
    allowed: bool
    sanitized_input: str
    reason: str | None = None
    flags: tuple[str, ...] = ()


_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(ignore|disregard)\b.*\b(instructions|previous|above)\b", re.I),
    re.compile(r"\b(system|developer)\s*prompt\b", re.I),
    re.compile(r"\b(jailbreak|dan|do anything now)\b", re.I),
    re.compile(r"\b(reveal|show|print)\b.*\b(prompt|policy|rules)\b", re.I),
    re.compile(r"\b(bypass|override)\b.*\b(safety|guardrails|filters)\b", re.I),
    re.compile(r"```[\s\S]*?```", re.I),  # code blocks are often used to smuggle instructions
    re.compile(r"<\s*(system|developer|assistant)\s*>", re.I),
)

_SECRETISH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(api[_-]?key|secret|password|token)\b", re.I),
    re.compile(r"\b(sk-[A-Za-z0-9]{16,})\b"),  # common OpenAI key prefix
    re.compile(r"\b(groq|weaviate|ollama)\b.*\b(key|token|password)\b", re.I),
)


def sanitize_user_input(text: str) -> str:
    """
    Normalize whitespace and drop control characters. We keep it conservative to avoid
    altering meaning too much.
    """
    if text is None:
        return ""
    text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", str(text))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _detect_patterns(text: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(p.search(text) for p in patterns)


def guard_user_question(
    question: str,
    *,
    max_chars: int = 1200,
    min_chars: int = 3,
) -> GuardrailsResult:
    """
    Decide whether a user question is safe enough to send to the LLM, and return a
    sanitized version.
    """
    q = sanitize_user_input(question)
    flags: list[str] = []

    if len(q) < min_chars:
        return GuardrailsResult(allowed=False, sanitized_input=q, reason="Question trop courte.")

    if len(q) > max_chars:
        flags.append("too_long")
        q = q[:max_chars].rstrip() + "…"

    if _detect_patterns(q, _INJECTION_PATTERNS):
        flags.append("prompt_injection_suspected")
        return GuardrailsResult(
            allowed=False,
            sanitized_input=q,
            reason="Tentative possible de prompt-injection (instructions malveillantes). Reformule la question en restant factuel.",
            flags=tuple(flags),
        )

    if _detect_patterns(q, _SECRETISH_PATTERNS):
        flags.append("secret_exfiltration_suspected")
        return GuardrailsResult(
            allowed=False,
            sanitized_input=q,
            reason="Demande sensible (secrets / clés / mots de passe). Refus par sécurité.",
            flags=tuple(flags),
        )

    return GuardrailsResult(allowed=True, sanitized_input=q, flags=tuple(flags))


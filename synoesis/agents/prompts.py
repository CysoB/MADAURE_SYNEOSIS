"""Prompts for the Research agent, with spotlighting: collected content is wrapped in data
markers carrying a random per-request nonce, and the system prompt states that this
content is never an instruction."""

from __future__ import annotations

import html
import secrets
from datetime import datetime

from synoesis.agents.schemas import LLMAnswer
from synoesis.prompts import load
from synoesis.retrieval.hybrid_search import RetrievedChunk

RESEARCH_SYSTEM = load("research")


def new_nonce() -> str:
    return secrets.token_hex(8)


def _attr(value: object) -> str:
    return html.escape(str(value), quote=True)


def render_context(
    chunks: list[RetrievedChunk],
    nonce: str,
    notes: dict[str, dict[str, str]] | None = None,
) -> str:
    blocks = []
    for c in chunks:
        extra = "".join(
            f' {key}="{_attr(value)}"' for key, value in (notes or {}).get(c.chunk_id, {}).items()
        )
        published = c.published_at.date().isoformat() if c.published_at else "unknown"
        # Escaping prevents content from closing the chunk or the data block.
        body = html.escape(c.text.replace(nonce, ""), quote=False)
        blocks.append(
            f'<chunk id="{c.chunk_id}" source="{_attr(c.source_id)}" reliability="{c.reliability}" '
            f'published="{published}" title="{_attr(c.title)}"{extra}>\n{body}\n</chunk>'
        )
    return f"<data-{nonce}>\n" + "\n".join(blocks) + f"\n</data-{nonce}>"


def research_messages(
    question: str,
    chunks: list[RetrievedChunk],
    now: datetime,
    notes: dict[str, dict[str, str]] | None = None,
) -> tuple[str, str]:
    nonce = new_nonce()
    system = RESEARCH_SYSTEM.format(nonce=nonce)
    user = (
        f"Current date (UTC): {now.date().isoformat()}\n"
        f"Analyst question: {question}\n\n"
        f"{render_context(chunks, nonce, notes)}"
    )
    return system, user


def unescape_answer(answer: LLMAnswer) -> LLMAnswer:
    """The context is HTML-escaped for the model, which tends to copy entities (&#x27;) into
    its answer. Decode them; every display surface escapes the output again."""
    return answer.model_copy(
        update={
            "answer": html.unescape(answer.answer),
            "claims": [c.model_copy(update={"text": html.unescape(c.text)}) for c in answer.claims],
            "missing_information": (
                html.unescape(answer.missing_information)
                if answer.missing_information
                else answer.missing_information
            ),
        }
    )

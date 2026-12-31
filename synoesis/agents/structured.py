"""Controlled repair of a streamed Research answer.

The model is asked for LLMAnswer. A real Groq stream on 13 December 2026 returned
claims with `id` instead of `chunk_ids`, copied chunk attributes (`event`,
`confirmation`, `date`), and `missing_information` as a list. Those shapes fail
LLMAnswer (extra forbidden, chunk_ids required, missing_information must be a string).

Repair only rewrites that observed shape. It does not invent claims, citations, or
an answer. The repaired object is validated again. Anything still invalid is rejected.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError

from synoesis.agents.prompts import unescape_answer
from synoesis.agents.schemas import LLMAnswer

log = logging.getLogger(__name__)

CLAIM_ALIASES = ("id", "chunk_id")
CLAIM_COPIED = ("event", "confirmation", "date", "source", "reliability", "title", "published")
TOP_KEYS = {"answer", "claims", "missing_information", "sources"}


def _errors(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {
            "loc": [str(part) for part in err.get("loc", ())],
            "type": err.get("type"),
            "msg": err.get("msg"),
        }
        for err in exc.errors()
    ]


def repair_payload(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return a copy with the known model deviations rewritten, plus the repair names."""
    fixed = dict(data)
    repairs: list[str] = []
    missing = fixed.get("missing_information")
    if isinstance(missing, list):
        parts = [str(item).strip() for item in missing if str(item).strip()]
        fixed["missing_information"] = "; ".join(parts) if parts else None
        repairs.append("missing_information:list")
    elif missing is not None and not isinstance(missing, str):
        fixed["missing_information"] = str(missing)
        repairs.append("missing_information:coerced")
    claims = fixed.get("claims")
    if isinstance(claims, list):
        rewritten = []
        for claim in claims:
            if not isinstance(claim, dict):
                rewritten.append(claim)
                continue
            item = dict(claim)
            if "chunk_ids" not in item:
                alias = next(
                    (item.get(name) for name in CLAIM_ALIASES if isinstance(item.get(name), str)),
                    None,
                )
                if alias:
                    item["chunk_ids"] = [alias]
                    repairs.append("claims.chunk_ids")
            elif isinstance(item.get("chunk_ids"), str):
                item["chunk_ids"] = [item["chunk_ids"]]
                repairs.append("claims.chunk_ids:string")
            for key in list(item):
                if key in CLAIM_COPIED or (key in CLAIM_ALIASES and "chunk_ids" in item):
                    item.pop(key, None)
                    repairs.append(f"claims.drop:{key}")
            rewritten.append(item)
        fixed["claims"] = rewritten
    sources = fixed.get("sources")
    if isinstance(sources, list):
        ids: list[str] = []
        changed = False
        for item in sources:
            if isinstance(item, str):
                ids.append(item)
            elif isinstance(item, dict):
                ident = item.get("id") or item.get("chunk_id")
                if isinstance(ident, str):
                    ids.append(ident)
                    changed = True
        if changed:
            fixed["sources"] = ids
            repairs.append("sources:objects")
    if isinstance(fixed.get("answer"), str) and isinstance(fixed.get("claims"), list):
        # Left out by the model (31 December 2026): the code rebuilds the sources from the
        # claims, and « nothing said to be missing » is null. The answer itself is never guessed.
        for key, nothing in (("missing_information", None), ("sources", [])):
            if key not in fixed:
                fixed[key] = nothing
                repairs.append(f"{key}:absent")
    extra = [key for key in fixed if key not in TOP_KEYS]
    for key in extra:
        fixed.pop(key, None)
        repairs.append(f"drop:{key}")
    return fixed, repairs


def parse_answer(raw: str) -> tuple[LLMAnswer | None, dict[str, Any]]:
    """Validate raw model JSON. Repair once, then validate again. Never skip validation."""
    trace: dict[str, Any] = {"schema": "LLMAnswer", "repair": [], "errors": [], "retry": "none"}
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()
        trace["repair"].append("fence")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        trace["errors"] = [{"loc": [], "type": "json", "msg": str(exc)[:180]}]
        log.warning("qa schema json failed: %s", trace["errors"])
        return None, trace
    if not isinstance(data, dict):
        trace["errors"] = [{"loc": [], "type": "type", "msg": "root is not an object"}]
        return None, trace
    try:
        return unescape_answer(LLMAnswer.model_validate(data)), trace
    except ValidationError as exc:
        trace["errors"] = _errors(exc)
        log.warning("qa schema rejected: %s", trace["errors"])
    repaired, repairs = repair_payload(data)
    trace["repair"] = repairs
    try:
        answer = unescape_answer(LLMAnswer.model_validate(repaired))
    except ValidationError as exc:
        trace["errors"] = _errors(exc)
        trace["retry"] = "repair_failed"
        log.warning("qa schema still invalid after repair: %s", trace["errors"])
        return None, trace
    trace["retry"] = "repaired"
    log.info("qa schema repaired: %s", repairs)
    return answer, trace

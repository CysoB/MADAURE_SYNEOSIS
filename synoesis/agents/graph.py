"""QA orchestration: router, then T0 (SQL), T1 (small LangGraph: retrieve -> generate ->
verify), or an honest "not available" answer. `ask_stream` runs the same T1 steps but
streams the answer text, then sends the verified structured result."""

from __future__ import annotations

import html
import logging
import time
from collections.abc import Callable, Generator, Iterator
from typing import Any, TypedDict

from langchain_core.utils.json import parse_partial_json
from langgraph.graph import END, StateGraph
from pydantic import ValidationError
from sqlalchemy.orm import Session

from synoesis.agents.citations import VerifiedAnswer
from synoesis.agents.evidence import EventLookup, chunk_notes, group_by_event
from synoesis.agents.prompts import unescape_answer
from synoesis.agents.router import Route, route
from synoesis.agents.schemas import (
    AskContext,
    EventEvidence,
    Intent,
    LLMAnswer,
    QAResponse,
    Tier,
    Usage,
)
from synoesis.agents.structured import parse_answer
from synoesis.agents.t0_queries import answer_t0
from synoesis.agents.t1_research import ResearchAgent
from synoesis.core.metrics import ASK_LATENCY, ASK_TOTAL, CITATIONS_REMOVED
from synoesis.core.telemetry import (
    SYN_BUDGET_LEFT,
    SYN_CHUNK_IDS,
    SYN_TAINTED,
    SYN_TIER,
    SYN_TTFT_MS,
    current_trace_id,
    get_tracer,
)
from synoesis.llm.budgets import Budget, BudgetExceeded
from synoesis.llm.provider import LLMError
from synoesis.retrieval.hybrid_search import RetrievedChunk

log = logging.getLogger(__name__)

T2_REDIRECT = (
    "Cette question relève d'une investigation T2 (plan, agents Research et Correlation, "
    "vérification indépendante{foresight}) : lancez-la depuis le panneau Investigation "
    "(POST /investigations). Raison du routage : {reason}."
)


class T1State(TypedDict, total=False):
    question: str
    query: str
    route: Route
    budget: Budget
    chunks: list[RetrievedChunk]
    index: dict[str, EventEvidence]
    llm_answer: LLMAnswer | None
    usage: Usage
    verified: VerifiedAnswer | None
    error: str | None


def retrieve_step(
    agent: ResearchAgent, lookup: EventLookup | None, query: str, r: Route
) -> T1State:
    with get_tracer().start_as_current_span("qa.retrieve") as span:
        chunks = agent.retrieve(query, r.filters)
        span.set_attribute(SYN_CHUNK_IDS, [c.chunk_id for c in chunks])
        span.set_attribute(SYN_TAINTED, bool(chunks))
        index = lookup([c.chunk_id for c in chunks]) if lookup and chunks else {}
        span.set_attribute("synoesis.events", len({e.event_id for e in index.values()}))
    return {"chunks": chunks, "index": index}


def verify_step(
    agent: ResearchAgent, answer: LLMAnswer, chunks: list[RetrievedChunk]
) -> VerifiedAnswer:
    with get_tracer().start_as_current_span("qa.verify_citations") as span:
        verified = agent.verify(answer, chunks)
        span.set_attribute("synoesis.claims_removed", len(verified.removed))
    CITATIONS_REMOVED.inc(len(verified.removed))
    return verified


def build_t1_graph(agent: ResearchAgent, lookup: EventLookup | None = None) -> Any:
    tracer = get_tracer()

    def retrieve(state: T1State) -> T1State:
        return retrieve_step(agent, lookup, state.get("query") or state["question"], state["route"])

    def generate(state: T1State) -> T1State:
        with tracer.start_as_current_span("qa.generate"):
            try:
                result = agent.generate(
                    state["question"],
                    state["chunks"],
                    state["budget"],
                    chunk_notes(state.get("index") or {}),
                )
            except (LLMError, BudgetExceeded, ValidationError) as exc:
                log.warning(
                    "generation failed agent=research step=generate error=%s", type(exc).__name__
                )
                return {
                    "llm_answer": None,
                    "error": "la génération n'a pas produit de réponse validée",
                }
        usage = Usage(
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            calls=state["budget"].calls,
            model=f"{result.provider}:{result.model}",
        )
        return {"llm_answer": unescape_answer(result.output), "usage": usage}

    def verify(state: T1State) -> T1State:
        answer = state["llm_answer"]
        assert answer is not None
        return {"verified": verify_step(agent, answer, state["chunks"])}

    graph = StateGraph(T1State)
    graph.add_node("retrieve", retrieve)
    graph.add_node("generate", generate)
    graph.add_node("verify", verify)
    graph.set_entry_point("retrieve")
    graph.add_conditional_edges("retrieve", lambda s: "generate" if s["chunks"] else END)
    graph.add_conditional_edges("generate", lambda s: "verify" if s.get("llm_answer") else END)
    graph.add_edge("verify", END)
    return graph.compile()


def _t1_response(question: str, r: Route, state: T1State) -> QAResponse:
    base: dict[str, Any] = {
        "question": question,
        "tier": Tier.T1,
        "intent": r.intent,
        "filters": r.filters.model_dump(mode="json"),
        "usage": state.get("usage") or Usage(),
    }
    if not state.get("chunks"):
        return QAResponse(
            **base,
            answer="Aucun document pertinent dans le périmètre demandé.",
            abstained=True,
            abstention_reason="aucun document pertinent (filtres, sources en probation et textes "
            "suspects d'injection exclus)",
        )
    verified = state.get("verified")
    if verified is None:
        return QAResponse(
            **base,
            answer="La génération a échoué ; aucune réponse non vérifiée n'est affichée.",
            abstained=True,
            abstention_reason=state.get("error"),
        )
    llm = state["llm_answer"]
    assert llm is not None
    if verified.abstain:
        return QAResponse(
            **base,
            answer="Je ne peux pas répondre de façon sourcée avec les documents disponibles.",
            abstained=True,
            removed_claims=verified.removed,
            abstention_reason="aucune affirmation n'a de citation valable",
            missing_information=llm.missing_information,
        )
    return QAResponse(
        **base,
        answer=llm.answer,
        claims=verified.claims,
        sources=verified.sources,
        events=group_by_event(verified.sources, state.get("index") or {}),
        missing_information=llm.missing_information,
        removed_claims=verified.removed,
    )


def apply_context(question: str, r: Route, context: AskContext | None) -> tuple[str, Route]:
    """Fills filters the question leaves open from the UI context; returns the search query."""
    if context is None:
        return question, r
    f = r.filters
    carried = [c.upper() for c in context.countries]
    countries = (
        list(dict.fromkeys([*carried, *f.countries])) if context.focus else (f.countries or carried)
    )
    filters = f.model_copy(
        update={
            "countries": countries,
            "date_from": f.date_from or context.date_from,
            "date_to": f.date_to or context.date_to,
        }
    )
    extra = " ".join(part for part in (context.entity_name, context.focus) if part)
    query = f"{question} {extra}".strip() if extra else question
    return query, r.model_copy(update={"filters": filters})


class _AnswerStreamer:
    """Turns raw JSON deltas into the new suffix of the `answer` field."""

    def __init__(self) -> None:
        self.buffer = ""
        self.sent = ""

    def feed(self, delta: str) -> str:
        self.buffer += delta
        try:
            partial = parse_partial_json(self.buffer)
        except Exception:  # incomplete JSON is expected mid-stream
            return ""
        answer = partial.get("answer") if isinstance(partial, dict) else None
        if not isinstance(answer, str):
            return ""
        answer = html.unescape(answer)
        if not answer.startswith(self.sent) or len(answer) == len(self.sent):
            return ""
        new, self.sent = answer[len(self.sent) :], answer
        return new


class QAService:
    def __init__(
        self,
        agent: ResearchAgent,
        readonly_session: Callable[[], Any],
        budget_factory: Callable[[], Budget],
        event_lookup: EventLookup | None = None,
        claim_check: Callable[[QAResponse], QAResponse] | None = None,
    ) -> None:
        self.agent = agent
        self.claim_check = claim_check
        self.event_lookup = event_lookup
        self.t1 = build_t1_graph(agent, event_lookup)
        self.readonly_session = readonly_session
        self.budget_factory = budget_factory

    def ask(
        self, question: str, include_probation: bool = False, context: AskContext | None = None
    ) -> QAResponse:
        started = time.monotonic()
        with get_tracer().start_as_current_span("qa.ask") as span:
            r = route(question.strip(), include_probation=include_probation)
            query, r = apply_context(question.strip(), r, context)
            span.set_attribute(SYN_TIER, r.tier.value)
            span.set_attribute("synoesis.intent", r.intent.value if r.intent else "none")
            response = self._checked(self._dispatch(question.strip(), r, query))
            response.trace_id = current_trace_id()
        ASK_TOTAL.labels(response.tier.value, str(response.abstained).lower()).inc()
        ASK_LATENCY.labels(response.tier.value).observe(time.monotonic() - started)
        return response

    def ask_stream(
        self, question: str, include_probation: bool = False, context: AskContext | None = None
    ) -> Iterator[dict[str, Any]]:
        """Messages, in order: meta, token*, result, done. T0 and refusals skip tokens."""
        started = time.monotonic()
        question = question.strip()
        with get_tracer().start_as_current_span("qa.ask_stream") as span:
            r = route(question, include_probation=include_probation)
            query, r = apply_context(question, r, context)
            span.set_attribute(SYN_TIER, r.tier.value)
            yield {
                "type": "meta",
                "tier": r.tier.value,
                "intent": r.intent.value if r.intent else None,
                "filters": r.filters.model_dump(mode="json"),
                "trace_id": current_trace_id(),
            }
            if r.tier != Tier.T1:
                response = self._dispatch(question, r, query)
            else:
                response = yield from self._t1_stream(question, query, r, span)
            response = self._checked(response)
            response.trace_id = current_trace_id()
        ASK_TOTAL.labels(response.tier.value, str(response.abstained).lower()).inc()
        ASK_LATENCY.labels(response.tier.value).observe(time.monotonic() - started)
        yield {"type": "result", "response": response.model_dump(mode="json")}
        yield {"type": "done"}

    def _checked(self, response: QAResponse) -> QAResponse:
        if self.claim_check is None or response.tier != Tier.T1 or not response.claims:
            return response
        try:
            return self.claim_check(response)
        except Exception:  # verification must never break an answer
            log.exception("T1 light verification failed")
            return response

    def _t1_stream(
        self, question: str, query: str, r: Route, span: Any
    ) -> Generator[dict[str, Any], None, QAResponse]:
        state = retrieve_step(self.agent, self.event_lookup, query, r)
        if not state["chunks"]:
            return _t1_response(question, r, state)
        budget = self.budget_factory()
        streamer = _AnswerStreamer()
        first_token: float | None = None
        started = time.monotonic()
        try:
            with get_tracer().start_as_current_span("qa.generate"):
                notes = chunk_notes(state.get("index") or {})
                for delta in self.agent.stream(question, state["chunks"], budget, notes):
                    text = streamer.feed(delta)
                    if text:
                        if first_token is None:
                            first_token = time.monotonic()
                            span.set_attribute(SYN_TTFT_MS, (first_token - started) * 1000)
                        yield {"type": "token", "text": text}
            answer, trace = parse_answer(streamer.buffer)
            if answer is None:
                log.warning(
                    "qa validation failed agent=research step=stream schema=LLMAnswer "
                    "errors=%s repair=%s",
                    trace.get("errors"),
                    trace.get("repair"),
                )
                try:
                    result = self.agent.generate(question, state["chunks"], budget, notes)
                    answer = unescape_answer(result.output)
                    trace["retry"] = "regenerated"
                    log.info("qa validation retry succeeded agent=research")
                except (LLMError, BudgetExceeded, ValidationError) as retry_exc:
                    log.warning(
                        "qa validation retry failed agent=research error=%s",
                        type(retry_exc).__name__,
                    )
                    yield {"type": "error", "message": "La génération a échoué."}
                    return _t1_response(
                        question,
                        r,
                        {**state, "error": "sortie du modèle non conforme au schéma attendu"},
                    )
        except (LLMError, BudgetExceeded, ValidationError) as exc:
            log.warning(
                "streamed generation failed agent=research step=stream error=%s",
                type(exc).__name__,
            )
            yield {"type": "error", "message": "La génération a échoué."}
            return _t1_response(
                question,
                r,
                {**state, "error": "la génération n'a pas produit de réponse validée"},
            )
        span.set_attribute(SYN_BUDGET_LEFT, max(budget.max_tokens - budget.tokens, 0))
        usage = Usage(
            input_tokens=budget.input_tokens,
            output_tokens=budget.output_tokens,
            calls=budget.calls,
            model=getattr(self.agent.provider, "name", None),
        )
        verified = verify_step(self.agent, answer, state["chunks"])
        return _t1_response(
            question, r, {**state, "llm_answer": answer, "usage": usage, "verified": verified}
        )

    def _dispatch(self, question: str, r: Route, query: str | None = None) -> QAResponse:
        filters = r.filters.model_dump(mode="json")
        if r.tier == Tier.REJECTED:
            return QAResponse(
                question=question,
                tier=r.tier,
                filters=filters,
                abstained=True,
                answer="Question refusée : elle contient des instructions plutôt "
                "qu'une demande d'information.",
                abstention_reason=r.reason,
            )
        if r.tier in (Tier.T2, Tier.UNAVAILABLE):
            foresight = ", Foresight" if r.intent == Intent.FORECAST else ""
            return QAResponse(
                question=question,
                tier=r.tier,
                intent=r.intent,
                filters=filters,
                answer=T2_REDIRECT.format(foresight=foresight, reason=r.reason),
                abstained=True,
                abstention_reason="requires a T2 investigation",
            )
        if r.tier == Tier.T0:
            with self.readonly_session() as session:
                assert isinstance(session, Session)
                return answer_t0(session, question, r)
        state = self.t1.invoke(
            {
                "question": question,
                "query": query or question,
                "route": r,
                "budget": self.budget_factory(),
            }
        )
        return _t1_response(question, r, state)

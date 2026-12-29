"""Investigation plan: written by the supervisor BEFORE any document is read, validated by
code, then frozen by its SHA-256. Retrieved content can never change it; one replan is
allowed, and only on a structural signal (not enough evidence, budget exhausted)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from synoesis.agents.t2.protocol import Task
from synoesis.core.geo import country_fr
from synoesis.llm.budgets import Budget
from synoesis.llm.provider import LLMProvider

WorkerName = Literal["research", "correlation", "foresight", "contradictor", "hypotheses"]
# Critics test the other workers' reading. Code adds them when the supervisor forgets.
CRITICS = ("contradictor", "hypotheses")

# Read-only tools each worker may call. Anything else is refused and traced.
TOOL_WHITELIST: dict[str, frozenset[str]] = {
    "research": frozenset({"hybrid_search", "events_search", "entity_card"}),
    "correlation": frozenset({"graph_neighbors", "graph_path", "events_nearby", "signals_zone"}),
    "foresight": frozenset({"forecasts", "events_search", "graph_neighbors"}),
    "contradictor": frozenset({"hybrid_search", "events_search"}),
    "hypotheses": frozenset({"events_search"}),
}
REPLAN_SIGNALS = frozenset({"insufficient_evidence", "budget_exhausted"})


class PlannedStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9_-]{1,24}$")
    question: str = Field(min_length=3, max_length=300)
    agent: WorkerName
    tools: list[str] = Field(min_length=1, max_length=4)
    max_tokens: int = Field(ge=500, le=40_000)
    max_calls: int = Field(ge=1, le=4)


class InvestigationPlan(BaseModel):
    """What the supervisor must output (unexpected fields invalidate it)."""

    model_config = ConfigDict(extra="forbid")
    objective: str = Field(max_length=400)
    steps: list[PlannedStep] = Field(min_length=1)
    stop_criterion: str = Field(max_length=300)


class PlanError(ValueError):
    """The plan breaks a structural rule: it is rejected, never executed."""


@dataclass(frozen=True)
class PlanLimits:
    max_steps: int
    max_tokens: int
    max_calls: int
    worker_max_tokens: int
    prospective: bool


def validate_plan(plan: InvestigationPlan, limits: PlanLimits) -> InvestigationPlan:
    workers = [s for s in plan.steps if s.agent not in CRITICS]
    if len(workers) > limits.max_steps:
        raise PlanError(f"{len(workers)} steps > {limits.max_steps}")
    if not workers:
        raise PlanError("a plan needs at least one collecting step")
    for critic in CRITICS:
        if sum(s.agent == critic for s in plan.steps) > 1:
            raise PlanError(f"more than one {critic} step")
    ids = [s.id for s in plan.steps]
    if len(set(ids)) != len(ids):
        raise PlanError("duplicate step ids")
    for step in plan.steps:
        refused = set(step.tools) - TOOL_WHITELIST[step.agent]
        if refused:
            raise PlanError(f"step {step.id}: tools {sorted(refused)} not allowed for {step.agent}")
        if step.max_tokens > limits.worker_max_tokens:
            raise PlanError(f"step {step.id}: {step.max_tokens} tokens > worker budget")
        if step.agent == "foresight" and not limits.prospective:
            raise PlanError("foresight step in a non-prospective question")
    if sum(s.max_tokens for s in plan.steps) > limits.max_tokens:
        raise PlanError("steps exceed the investigation token budget")
    if sum(s.max_calls for s in plan.steps) + 3 > limits.max_calls:  # + supervisor/reporter/judge
        raise PlanError("steps exceed the investigation call budget")
    return plan


def with_critics(plan: InvestigationPlan, limits: PlanLimits) -> InvestigationPlan:
    """Add the missing critics as long as the plan stays inside its limits."""
    for critic, tools in (("contradictor", ["hybrid_search"]), ("hypotheses", ["events_search"])):
        if any(s.agent == critic for s in plan.steps):
            continue
        step = PlannedStep(
            id=critic,
            question=plan.objective[:300] if len(plan.objective) >= 3 else "analyst question",
            agent=critic,
            tools=tools,
            max_tokens=min(limits.worker_max_tokens, 6000),
            max_calls=1,
        )
        larger = plan.model_copy(update={"steps": [*plan.steps, step]})
        try:
            plan = validate_plan(larger, limits)
        except PlanError:
            continue
    return plan


def plan_hash(plan: InvestigationPlan) -> str:
    canonical = json.dumps(plan.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class FrozenPlan:
    plan: InvestigationPlan
    sha256: str
    revision: int = 0

    @classmethod
    def freeze(cls, plan: InvestigationPlan, revision: int = 0) -> FrozenPlan:
        return cls(plan.model_copy(deep=True), plan_hash(plan), revision)

    def check(self) -> None:
        if plan_hash(self.plan) != self.sha256:
            raise PlanError("plan altered after freezing")

    def tasks(self) -> list[Task]:
        return [
            Task(
                id=s.id,
                question=s.question,
                agent=s.agent,
                tools=list(s.tools),
                max_tokens=s.max_tokens,
                max_calls=s.max_calls,
            )
            for s in self.plan.steps
        ]


SUPERVISOR_SYSTEM = """You are the supervisor of SYNOESIS, an OSINT investigation platform.
You write an investigation PLAN for the analyst's question. You have not read any document
and you must not answer the question.

Workers and the only tools they may use:
- research: hybrid_search (documents), events_search (detected events), entity_card
- correlation: graph_neighbors, graph_path (entity graph), events_nearby (space-time
  proximity), signals_zone (flights, ships, connectivity, straits anomalies)
- foresight: forecasts (statistical forecasts), events_search, graph_neighbors.
  Use foresight ONLY if the question asks about the future.
- contradictor: hybrid_search, events_search. Looks for denials and facts that go against the
  expected answer. At most one step.
- hypotheses: events_search. Compares rival hypotheses once the evidence is in. At most one.

Rules:
- 1 to {max_steps} collecting steps; each step has a short id (a-z, 0-9, _ or -), a focused
  sub-question, one worker, 1 to 3 tools from that worker's list, a token budget
  (at most {worker_tokens}) and 1 to 2 LLM calls.
- The sum of step budgets must stay under {total_tokens} tokens.
- stop_criterion: when the evidence is sufficient to answer.
- Output a JSON object with exactly the keys: objective, steps, stop_criterion."""


def supervisor_messages(question: str, limits: PlanLimits, context: str) -> tuple[str, str]:
    system = SUPERVISOR_SYSTEM.format(
        max_steps=limits.max_steps,
        worker_tokens=limits.worker_max_tokens,
        total_tokens=limits.max_tokens - 12_000,
    )
    user = (
        f"Analyst question: {question}\n"
        f"Detected scope (from the question only): {context}\n"
        f"Prospective question: {'yes' if limits.prospective else 'no'}"
    )
    return system, user


def default_plan(question: str, limits: PlanLimits) -> InvestigationPlan:
    """Deterministic plan used when the supervisor model fails or returns an invalid plan."""
    budget = min(limits.worker_max_tokens, 6000)
    question = question.strip() if len(question.strip()) >= 3 else "analyst question"
    steps = [
        PlannedStep(
            id="facts",
            question=question[:300],
            agent="research",
            tools=["hybrid_search", "events_search"],
            max_tokens=budget,
            max_calls=1,
        ),
        PlannedStep(
            id="links",
            question=question[:300],
            agent="correlation",
            tools=["graph_neighbors", "events_nearby", "signals_zone"],
            max_tokens=budget,
            max_calls=1,
        ),
    ]
    if limits.prospective:
        steps.append(
            PlannedStep(
                id="outlook",
                question=question[:300],
                agent="foresight",
                tools=["forecasts", "events_search"],
                max_tokens=budget,
                max_calls=1,
            )
        )
    return InvestigationPlan(
        objective=question[:400],
        steps=steps[: limits.max_steps],
        stop_criterion="every step has returned its evidence",
    )


def fixed_plan(
    flow: str, question: str, limits: PlanLimits, countries: Sequence[str]
) -> InvestigationPlan | None:
    """Recurring investigations: same steps each time, no call to the supervisor. None for an
    open question, whose plan is still written by the supervisor."""
    budget = min(limits.worker_max_tokens, 6000)
    topic = question.strip()[:220] or "analyst question"
    docs, facts = ["hybrid_search", "events_search"], ["events_search", "hybrid_search"]
    named = [country_fr(c) for c in countries]
    rows: list[tuple[str, WorkerName, str, list[str]]]
    if flow == "compare" and len(named) == 2:
        rows = [
            (f"side-{n}", "research", f"{topic} ({name})", docs) for n, name in enumerate(named, 1)
        ]
    elif flow == "country_profile":
        rows = [
            ("events", "research", f"{topic} : événements récents", facts),
            (
                "actors",
                "correlation",
                f"{topic} : acteurs et liens",
                ["graph_neighbors", "events_nearby"],
            ),
            ("signals", "correlation", f"{topic} : signaux de la zone", ["signals_zone"]),
        ]
    elif flow == "timeline":
        rows = [
            ("events", "research", f"{topic} : événements datés, dans l'ordre", ["events_search"]),
            ("texts", "research", f"{topic} : dates dans les articles", ["hybrid_search"]),
        ]
    elif flow == "actor":
        rows = [
            (
                "card",
                "research",
                f"{topic} : ce que disent les sources",
                ["entity_card", "hybrid_search"],
            ),
            ("links", "correlation", f"{topic} : liens avec d'autres acteurs", ["graph_neighbors"]),
        ]
    elif flow == "judgment":
        rows = [("facts", "research", topic, docs)]
    else:
        return None
    steps = [
        PlannedStep(id=i, question=q[:300], agent=a, tools=t, max_tokens=budget, max_calls=1)
        for i, a, q, t in rows[: limits.max_steps]
    ]
    return InvestigationPlan(
        objective=question.strip()[:400], steps=steps,
        stop_criterion="every step of the fixed plan has returned",
    )  # fmt: skip


def make_plan(
    provider: LLMProvider,
    question: str,
    limits: PlanLimits,
    context: str,
    budget: Budget,
    flow: str = "investigation",
    countries: Sequence[str] = (),
) -> tuple[FrozenPlan, str]:
    """Supervisor plan (heavy model), validated then frozen; falls back to the default plan.
    Returns the frozen plan and where it came from ("supervisor" or "default: <reason>")."""
    if known := fixed_plan(flow, question, limits, countries):
        return FrozenPlan.freeze(
            with_critics(validate_plan(known, limits), limits)
        ), f"flow: {flow}"
    system, user = supervisor_messages(question, limits, context)
    try:
        result = provider.generate(
            system, user, InvestigationPlan, "large", budget, "t2.supervisor"
        )
        plan = with_critics(validate_plan(result.output, limits), limits)
        return FrozenPlan.freeze(plan), "supervisor"
    except Exception as exc:  # invalid plan, LLM error, budget: never run an unchecked plan
        reason = f"default: {type(exc).__name__}: {str(exc)[:160]}"
        plan = with_critics(validate_plan(default_plan(question, limits), limits), limits)
        return FrozenPlan.freeze(plan), reason

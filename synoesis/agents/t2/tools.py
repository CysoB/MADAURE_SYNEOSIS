"""Read-only tools behind a per-worker whitelist.

The tools a worker calls come from the frozen plan, and their arguments from the analyst's
question and the router's filters: never from retrieved content. A call outside the
whitelist is refused and traced, whatever asked for it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from synoesis.agents.t2.plan import TOOL_WHITELIST
from synoesis.agents.t2.protocol import Evidence
from synoesis.retrieval.hybrid_search import SearchFilters


@dataclass(frozen=True)
class ToolArgs:
    """Arguments built by code from the question and the route, never by a model."""

    query: str
    filters: SearchFilters
    entity_ids: list[str] = field(default_factory=list)
    limit: int = 8


class Toolbox(Protocol):
    def hybrid_search(self, args: ToolArgs) -> list[Evidence]: ...
    def events_search(self, args: ToolArgs) -> list[Evidence]: ...
    def entity_card(self, args: ToolArgs) -> list[Evidence]: ...
    def graph_neighbors(self, args: ToolArgs) -> list[Evidence]: ...
    def graph_path(self, args: ToolArgs) -> list[Evidence]: ...
    def events_nearby(self, args: ToolArgs) -> list[Evidence]: ...
    def signals_zone(self, args: ToolArgs) -> list[Evidence]: ...
    def forecasts(self, args: ToolArgs) -> list[Evidence]: ...


class ToolNotAllowedError(PermissionError):
    pass


ALL_TOOLS = frozenset().union(*TOOL_WHITELIST.values())


class ToolGate:
    def __init__(self, toolbox: Toolbox, on_event: Callable[[str, dict[str, Any]], None]) -> None:
        self.toolbox = toolbox
        self.on_event = on_event
        self.calls: list[tuple[str, str]] = []

    def call(self, agent: str, tool: str, args: ToolArgs) -> list[Evidence]:
        if tool not in TOOL_WHITELIST.get(agent, frozenset()) or tool not in ALL_TOOLS:
            self.on_event("tool.refused", {"agent": agent, "tool": tool})
            raise ToolNotAllowedError(f"{agent} may not call {tool}")
        self.calls.append((agent, tool))
        evidence: list[Evidence] = getattr(self.toolbox, tool)(args)
        # Whatever a tool returns is external content: it stays tainted.
        return [e.model_copy(update={"tainted": True}) for e in evidence]

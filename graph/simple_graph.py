"""Small synchronous fallback for the subset of LangGraph used by this app.

It is not intended to replace LangGraph in production. It lets rule-only mode,
API smoke tests, and offline demonstrations run when the optional LangGraph
package is unavailable. When LangGraph is installed, ``graph.builder`` uses the
real implementation automatically.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, MutableMapping, Optional

END = "__END__"
Node = Callable[[MutableMapping[str, Any]], Optional[Mapping[str, Any]]]
Route = Callable[[MutableMapping[str, Any]], str]


class StateGraph:
    def __init__(self, _state_type: Any = None) -> None:
        self._nodes: Dict[str, Node] = {}
        self._entry_point: Optional[str] = None
        self._edges: Dict[str, str] = {}
        self._conditional: Dict[str, tuple[Route, Dict[str, str]]] = {}

    def add_node(self, name: str, node: Node) -> None:
        if name in self._nodes:
            raise ValueError(f"Duplicate graph node: {name}")
        self._nodes[name] = node

    def set_entry_point(self, name: str) -> None:
        self._entry_point = name

    def add_edge(self, source: str, destination: str) -> None:
        self._edges[source] = destination

    def add_conditional_edges(
        self,
        source: str,
        route: Route,
        mapping: Mapping[str, str],
    ) -> None:
        self._conditional[source] = (route, dict(mapping))

    def compile(self) -> "CompiledGraph":
        if not self._entry_point:
            raise ValueError("Graph entry point is not configured")
        if self._entry_point not in self._nodes:
            raise ValueError(f"Unknown graph entry point: {self._entry_point}")
        return CompiledGraph(
            nodes=dict(self._nodes),
            entry_point=self._entry_point,
            edges=dict(self._edges),
            conditional=dict(self._conditional),
        )


@dataclass
class CompiledGraph:
    nodes: Dict[str, Node]
    entry_point: str
    edges: Dict[str, str]
    conditional: Dict[str, tuple[Route, Dict[str, str]]]
    max_steps: int = 64

    def invoke(self, initial_state: Mapping[str, Any]) -> Dict[str, Any]:
        state: Dict[str, Any] = dict(initial_state)
        current = self.entry_point

        for _ in range(self.max_steps):
            if current == END:
                return state
            node = self.nodes.get(current)
            if node is None:
                raise RuntimeError(f"Unknown graph node reached: {current}")

            update = node(state)
            if update:
                if not isinstance(update, Mapping):
                    raise TypeError(
                        f"Graph node {current!r} returned {type(update).__name__}; "
                        "a mapping was expected"
                    )
                state.update(update)

            if current in self.conditional:
                route_fn, mapping = self.conditional[current]
                route_key = route_fn(state)
                if route_key not in mapping:
                    raise RuntimeError(
                        f"Node {current!r} produced unmapped route {route_key!r}"
                    )
                current = mapping[route_key]
            elif current in self.edges:
                current = self.edges[current]
            else:
                return state

        raise RuntimeError(
            f"Graph exceeded {self.max_steps} steps; possible routing loop"
        )

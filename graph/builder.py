"""Build and run the finance-agent workflow."""
from __future__ import annotations

from functools import partial
from typing import Any, Dict, Optional

try:
    from langgraph.graph import END, StateGraph
except ImportError:  # Offline/rule-only fallback
    from .simple_graph import END, StateGraph

from .agents import AgentOrchestrator, WriterOutput
from .router import route_after_clarification, should_continue_after_123, task_router
from .state import AgentState
from .tasks import get_task_executor
from .trace import TraceConfig, is_trace_enabled, trace_query

_TASK_ROUTES = {
    f"route_to_task_{number}": f"task_executor_{number}"
    for number in range(1, 10)
}


def query_preprocessor(state: AgentState) -> Dict[str, Any]:
    """Normalize a query while preserving the original intent."""
    original_query = state.get("query", "")

    try:
        result = AgentOrchestrator().process_query(original_query)
        writer_output: WriterOutput | None = result.get("writer_output")
        checker_output = result.get("checker_output")
        llm_conditions = (
            getattr(writer_output, "conditions", None)
            or result.get("llm_conditions")
            or {}
        )

        return {
            "original_query": original_query,
            "query": result["final_query"],
            "agent_query": writer_output.expanded_query if writer_output else None,
            "primary_query": writer_output.primary_query if writer_output else original_query,
            "expanded_query": writer_output.expanded_query if writer_output else original_query,
            "query_type": writer_output.query_type if writer_output else "info",
            "used_agent_query": result["used_agent_query"],
            "checker_judgement": (
                checker_output.judgement.value if checker_output else "OK"
            ),
            "llm_conditions": llm_conditions,
            "writer_used": True,
            "checker_used": checker_output is not None,
        }
    except Exception as exc:
        # Query preprocessing is optional. The deterministic parser can still
        # answer from the untouched user query.
        print(f"[Preprocessor] Error: {exc}, using original query")
        return {
            "original_query": original_query,
            "query": original_query,
            "agent_query": None,
            "query_type": "info",
            "used_agent_query": False,
            "checker_judgement": "OK",
            "llm_conditions": {},
            "writer_used": False,
            "checker_used": False,
        }


def _execute_task(state: AgentState, *, route: str) -> Dict[str, Any]:
    result = get_task_executor(route).execute(state)
    if route != "route_to_task_4":
        return result

    # A domain task can discover that required information is missing. Expose
    # Task 4 as the final handler instead of retaining the initial route.
    return {
        **result,
        "task_route": route,
        "routing_reason": (
            result.get("routing_reason") or "CLARIFICATION_OR_SCOPE_GUARD"
        ),
    }


def force_end_node(_state: AgentState) -> Dict[str, Any]:
    return {"result": "최대 재시도 횟수를 초과했습니다. 질문을 더 명확하게 해주세요."}


def build_graph() -> StateGraph:
    """Build the Writer → Router → Task workflow."""
    workflow = StateGraph(AgentState)
    workflow.add_node("query_preprocessor", query_preprocessor)
    workflow.add_node("task_router", task_router)
    for route, node_name in _TASK_ROUTES.items():
        workflow.add_node(node_name, partial(_execute_task, route=route))
    workflow.add_node("force_end_node", force_end_node)

    workflow.set_entry_point("query_preprocessor")
    workflow.add_edge("query_preprocessor", "task_router")
    workflow.add_conditional_edges(
        "task_router",
        lambda state: state.get("task_route", "route_to_task_4"),
        _TASK_ROUTES,
    )

    for task_number in (1, 2, 3):
        workflow.add_conditional_edges(
            f"task_executor_{task_number}",
            should_continue_after_123,
            {"route_to_task_4": "task_executor_4", "END": END},
        )

    workflow.add_conditional_edges(
        "task_executor_4",
        route_after_clarification,
        {
            "resubmit_to_router": "task_router",
            "force_end": "force_end_node",
            "END": END,
        },
    )

    for task_number in range(5, 10):
        workflow.add_edge(f"task_executor_{task_number}", END)
    workflow.add_edge("force_end_node", END)
    return workflow.compile()


def run_query(
    query: str,
    case_id: Optional[str] = None,
    trace: bool = False,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Run one query through the compiled workflow."""
    graph = build_graph()
    initial_state: AgentState = {"query": query, "turn_count": 0, **kwargs}

    if trace and not is_trace_enabled():
        TraceConfig.enable(impl_name="graph")

    if not is_trace_enabled():
        return graph.invoke(initial_state)

    with trace_query(query, case_id=case_id) as trace_context:
        result = graph.invoke(initial_state)
        trace_context.set_final_answer(
            answer=result.get("result", result.get("generated_answer", "")),
            answer_type=(
                "success"
                if result.get("generated_answer") != "SQL 조회 실패"
                else "error"
            ),
        )
        if result.get("task_route"):
            trace_context.set_routing(
                task_route=result.get("task_route", ""),
                routing_reason=result.get("routing_reason", ""),
                query_type_hint=result.get("query_type", ""),
            )
    return result

"""Finance agent graph package.

Exports are loaded lazily so importing a focused utility (for example the drift
checker) does not initialize OpenAI, the database, or the full workflow.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "AgentState": ("graph.state", "AgentState"),
    "task_router": ("graph.router", "task_router"),
    "build_graph": ("graph.builder", "build_graph"),
    "DriftDetector": ("graph.drift_detector", "DriftDetector"),
    "DriftCheckResult": ("graph.drift_detector", "DriftCheckResult"),
    "ImportantTokens": ("graph.drift_detector", "ImportantTokens"),
    "SafeSearch": ("graph.safe_search", "SafeSearch"),
    "create_safe_searcher": ("graph.safe_search", "create_safe_searcher"),
    "HybridConfig": ("graph.config", "HybridConfig"),
    "AgentMode": ("graph.config", "AgentMode"),
    "get_config": ("graph.config", "get_config"),
    "reload_config": ("graph.config", "reload_config"),
    "MetricsCollector": ("graph.metrics", "MetricsCollector"),
    "MetricsSummary": ("graph.metrics", "MetricsSummary"),
    "get_metrics_collector": ("graph.metrics", "get_metrics_collector"),
    "HybridWriterAgent": ("graph.agents", "HybridWriterAgent"),
    "HybridCheckerAgent": ("graph.agents", "HybridCheckerAgent"),
    "AgentOrchestrator": ("graph.agents", "AgentOrchestrator"),
    "WriterOutput": ("graph.agents", "WriterOutput"),
    "CheckerOutput": ("graph.agents", "CheckerOutput"),
    "CheckerJudgement": ("graph.agents", "CheckerJudgement"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(name) from exc
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value

"""
Debug Trace Module for Query Processing

Provides detailed JSON trace output for debugging query processing flow.
Activated via:
- Environment variable: AGENT_TRACE=1
- Programmatic: TraceConfig.enable()

Output location: artifacts/trace/{case_id}_{impl}.json
"""
import json
import os
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from contextlib import contextmanager


# =============================================================================
# Configuration
# =============================================================================

@dataclass
class TraceConfig:
    """Trace configuration (singleton pattern)"""
    enabled: bool = False
    output_dir: Path = field(default_factory=lambda: Path("artifacts/trace"))
    impl_name: str = "graph"  # or "answer_graphe"

    @classmethod
    def from_env(cls) -> "TraceConfig":
        """Load from environment variables"""
        enabled = os.getenv("AGENT_TRACE", "0") in ("1", "true", "True", "TRUE")
        output_dir = Path(os.getenv("AGENT_TRACE_DIR", "artifacts/trace"))
        impl_name = os.getenv("AGENT_TRACE_IMPL", "graph")
        return cls(enabled=enabled, output_dir=output_dir, impl_name=impl_name)

    @classmethod
    def enable(cls, output_dir: Optional[str] = None, impl_name: str = "graph"):
        """Programmatically enable tracing"""
        global _trace_config
        _trace_config = cls(
            enabled=True,
            output_dir=Path(output_dir) if output_dir else Path("artifacts/trace"),
            impl_name=impl_name
        )
        return _trace_config

    @classmethod
    def disable(cls):
        """Programmatically disable tracing"""
        global _trace_config
        _trace_config = cls(enabled=False)
        return _trace_config


_trace_config: Optional[TraceConfig] = None


def get_trace_config() -> TraceConfig:
    """Get trace configuration (lazy initialization)"""
    global _trace_config
    if _trace_config is None:
        _trace_config = TraceConfig.from_env()
    return _trace_config


def is_trace_enabled() -> bool:
    """Check if tracing is enabled"""
    return get_trace_config().enabled


# =============================================================================
# Trace Data Structures
# =============================================================================

@dataclass
class ParsedData:
    """Parsed query data"""
    stock_candidates: List[str] = field(default_factory=list)
    dates: List[str] = field(default_factory=list)
    date_range: Optional[Dict[str, str]] = None  # {"start": "...", "end": "..."}
    market: Optional[str] = None
    price_range: Optional[Dict[str, float]] = None  # {"min": ..., "max": ...}
    percentages: List[Dict[str, Any]] = field(default_factory=list)  # [{"op": ">=", "value": 5.0}]
    volume: Optional[int] = None
    volume_change: Optional[float] = None
    signal_type: Optional[str] = None
    compare_targets: List[str] = field(default_factory=list)
    compare_metric: Optional[str] = None
    raw_parsed: Optional[Dict[str, Any]] = None  # Full parsed result
    canonical_params: Optional[Dict[str, Any]] = None


@dataclass
class RoutingDecision:
    """Routing decision with reasoning"""
    task_route: str = ""
    routing_reason: str = ""
    matched_keywords: List[str] = field(default_factory=list)
    matched_patterns: List[str] = field(default_factory=list)
    query_type_hint: Optional[str] = None


@dataclass
class SqlExecution:
    """SQL execution details"""
    method_name: str = ""
    sql_template: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    row_count: int = 0
    execution_time_ms: float = 0.0
    table_or_view: str = ""


@dataclass
class FilterStep:
    """Filter step details"""
    step_name: str = ""
    before_count: int = 0
    after_count: int = 0
    filter_reason: str = ""
    excluded_items: List[str] = field(default_factory=list)


@dataclass
class TraceData:
    """Complete trace data for a single query"""
    # Metadata
    case_id: str = ""
    impl: str = "graph"
    timestamp: str = ""

    # 1) Raw query
    raw_query: str = ""

    # 2) Parsed data
    parsed: Optional[ParsedData] = None

    # 3) Routing decision
    routing: Optional[RoutingDecision] = None

    # 4) SQL executions
    sql_executions: List[SqlExecution] = field(default_factory=list)

    # 5) Filter steps
    filter_steps: List[FilterStep] = field(default_factory=list)

    # 6) Final answer
    final_answer: str = ""
    answer_type: str = ""  # "success", "no_results", "error"

    # Extra metadata
    execution_time_ms: float = 0.0
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization"""
        return asdict(self)


# =============================================================================
# Trace Collector (Context Manager)
# =============================================================================

class TraceCollector:
    """Collects trace data during query processing"""

    def __init__(self, raw_query: str, case_id: Optional[str] = None, impl: str = "graph"):
        self.data = TraceData(
            case_id=case_id or str(uuid.uuid4())[:8],
            impl=impl,
            timestamp=datetime.now().isoformat(),
            raw_query=raw_query,
            parsed=ParsedData(),
            routing=RoutingDecision(),
        )
        self._start_time = datetime.now()

    def set_parsed(
        self,
        stock_candidates: Optional[List[str]] = None,
        dates: Optional[List[str]] = None,
        date_range: Optional[Dict[str, str]] = None,
        market: Optional[str] = None,
        price_range: Optional[Dict[str, float]] = None,
        percentages: Optional[List[Dict[str, Any]]] = None,
        volume: Optional[int] = None,
        volume_change: Optional[float] = None,
        signal_type: Optional[str] = None,
        compare_targets: Optional[List[str]] = None,
        compare_metric: Optional[str] = None,
        raw_parsed: Optional[Dict[str, Any]] = None,
        canonical_params: Optional[Dict[str, Any]] = None,
    ):
        """Set parsed data"""
        if self.data.parsed is None:
            self.data.parsed = ParsedData()

        if stock_candidates:
            self.data.parsed.stock_candidates = stock_candidates
        if dates:
            self.data.parsed.dates = dates
        if date_range:
            self.data.parsed.date_range = date_range
        if market:
            self.data.parsed.market = market
        if price_range:
            self.data.parsed.price_range = price_range
        if percentages:
            self.data.parsed.percentages = percentages
        if volume is not None:
            self.data.parsed.volume = volume
        if volume_change is not None:
            self.data.parsed.volume_change = volume_change
        if signal_type:
            self.data.parsed.signal_type = signal_type
        if compare_targets:
            self.data.parsed.compare_targets = compare_targets
        if compare_metric:
            self.data.parsed.compare_metric = compare_metric
        if raw_parsed:
            self.data.parsed.raw_parsed = raw_parsed
        if canonical_params:
            self.data.parsed.canonical_params = canonical_params

    def set_routing(
        self,
        task_route: str,
        routing_reason: str,
        matched_keywords: Optional[List[str]] = None,
        matched_patterns: Optional[List[str]] = None,
        query_type_hint: Optional[str] = None,
    ):
        """Set routing decision"""
        if self.data.routing is None:
            self.data.routing = RoutingDecision()

        self.data.routing.task_route = task_route
        self.data.routing.routing_reason = routing_reason
        if matched_keywords:
            self.data.routing.matched_keywords = matched_keywords
        if matched_patterns:
            self.data.routing.matched_patterns = matched_patterns
        if query_type_hint:
            self.data.routing.query_type_hint = query_type_hint

    def add_sql_execution(
        self,
        method_name: str,
        sql_template: str = "",
        parameters: Optional[Dict[str, Any]] = None,
        row_count: int = 0,
        execution_time_ms: float = 0.0,
        table_or_view: str = "",
    ):
        """Add SQL execution record"""
        # Sanitize parameters (remove sensitive data, convert non-serializable)
        safe_params = {}
        if parameters:
            for k, v in parameters.items():
                if isinstance(v, (str, int, float, bool, type(None))):
                    safe_params[k] = v
                elif isinstance(v, (list, tuple)):
                    safe_params[k] = list(v)[:10]  # Limit list size
                else:
                    safe_params[k] = str(v)

        self.data.sql_executions.append(SqlExecution(
            method_name=method_name,
            sql_template=sql_template[:500] if sql_template else "",  # Truncate long SQL
            parameters=safe_params,
            row_count=row_count,
            execution_time_ms=execution_time_ms,
            table_or_view=table_or_view,
        ))

    def add_filter_step(
        self,
        step_name: str,
        before_count: int,
        after_count: int,
        filter_reason: str = "",
        excluded_items: Optional[List[str]] = None,
    ):
        """Add filter step record"""
        self.data.filter_steps.append(FilterStep(
            step_name=step_name,
            before_count=before_count,
            after_count=after_count,
            filter_reason=filter_reason,
            excluded_items=(excluded_items or [])[:20],  # Limit list size
        ))

    def set_final_answer(self, answer: str, answer_type: str = "success"):
        """Set final answer"""
        self.data.final_answer = answer[:1000]  # Truncate long answers
        self.data.answer_type = answer_type

    def add_error(self, error: str):
        """Add error message"""
        self.data.errors.append(error)

    def finalize(self) -> TraceData:
        """Finalize trace data"""
        self.data.execution_time_ms = (
            datetime.now() - self._start_time
        ).total_seconds() * 1000
        return self.data

    def save(self) -> Optional[Path]:
        """Save trace data to file"""
        config = get_trace_config()
        if not config.enabled:
            return None

        self.finalize()

        # Ensure output directory exists
        config.output_dir.mkdir(parents=True, exist_ok=True)

        # Generate filename
        filename = f"{self.data.case_id}_{self.data.impl}.json"
        filepath = config.output_dir / filename

        # Write JSON
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(self.data.to_dict(), f, ensure_ascii=False, indent=2)

        return filepath


# =============================================================================
# Context Manager for Easy Usage
# =============================================================================

# Thread-local storage for current trace
_current_trace: Optional[TraceCollector] = None


@contextmanager
def trace_query(raw_query: str, case_id: Optional[str] = None):
    """
    Context manager for tracing a query.

    Usage:
        with trace_query("삼성전자 종가", case_id="test_001") as trace:
            trace.set_parsed(stock_candidates=["삼성전자"])
            trace.set_routing("route_to_task_1", "DEFAULT")
            # ... processing ...
            trace.set_final_answer("85,000원")
        # Automatically saves on exit if tracing is enabled
    """
    global _current_trace

    config = get_trace_config()
    if not config.enabled:
        # Return a no-op trace if disabled
        yield TraceCollector(raw_query, case_id, config.impl_name)
        return

    trace = TraceCollector(raw_query, case_id, config.impl_name)
    _current_trace = trace
    try:
        yield trace
    finally:
        trace.save()
        _current_trace = None


def get_current_trace() -> Optional[TraceCollector]:
    """Get current trace collector (if any)"""
    return _current_trace


def trace_sql(
    method_name: str,
    sql_template: str = "",
    parameters: Optional[Dict[str, Any]] = None,
    row_count: int = 0,
    execution_time_ms: float = 0.0,
    table_or_view: str = "",
):
    """Helper to add SQL execution to current trace"""
    trace = get_current_trace()
    if trace:
        trace.add_sql_execution(
            method_name=method_name,
            sql_template=sql_template,
            parameters=parameters,
            row_count=row_count,
            execution_time_ms=execution_time_ms,
            table_or_view=table_or_view,
        )


def trace_filter(
    step_name: str,
    before_count: int,
    after_count: int,
    filter_reason: str = "",
    excluded_items: Optional[List[str]] = None,
):
    """Helper to add filter step to current trace"""
    trace = get_current_trace()
    if trace:
        trace.add_filter_step(
            step_name=step_name,
            before_count=before_count,
            after_count=after_count,
            filter_reason=filter_reason,
            excluded_items=excluded_items,
        )

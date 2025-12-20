"""
Metrics Collection Module

architecture.md 메트릭 수집 명세 구현:
- 규칙 기반 처리 횟수
- LLM 호출 횟수
- 드리프트 발생률
- 비용 추적
- 쿼리 타입별 통계 (query_parser.py 연동)
"""
from dataclasses import dataclass, field
from typing import Dict, Optional
from datetime import datetime
import threading


@dataclass
class QueryMetrics:
    """단일 쿼리 메트릭"""
    query_id: str
    timestamp: datetime
    method: str  # "rule_based" | "llm_enhanced"
    query_type: str  # "info" | "condition" | "navigation" | "concept"
    latency_ms: float
    drift_detected: bool
    parse_success: bool = True
    llm_calls: int = 0
    llm_cost_usd: float = 0.0


@dataclass
class MetricsSummary:
    """집계 메트릭 요약"""
    total_queries: int
    rule_based_count: int
    llm_used_count: int
    drift_count: int
    drift_ratio: float
    total_latency_ms: float
    avg_latency_ms: float
    total_cost_usd: float
    # 쿼리 타입별 통계
    query_type_counts: Dict[str, int] = field(default_factory=dict)
    parse_success_ratio: float = 0.0


class MetricsCollector:
    """
    메트릭 수집기 (Thread-safe)

    Usage (architecture.md):
        collector = get_metrics_collector()
        collector.record_query(...)
        summary = collector.get_summary()
        print(f"규칙 기반: {summary.rule_based_count}")
        print(f"드리프트 발생률: {summary.drift_ratio*100:.1f}%")
    """

    # LLM 비용 추정 (CLOVA HCX-003 기준)
    COST_PER_1K_INPUT_TOKENS = 0.003
    COST_PER_1K_OUTPUT_TOKENS = 0.015

    def __init__(self):
        self._lock = threading.Lock()
        self._queries: Dict[str, QueryMetrics] = {}
        self._counters = {
            "total": 0,
            "rule_based": 0,
            "llm_used": 0,
            "drift": 0,
            "parse_success": 0,
        }
        self._query_types: Dict[str, int] = {
            "info": 0,
            "condition": 0,
            "navigation": 0,
            "concept": 0,
            "unknown": 0,
        }
        self._totals = {
            "latency_ms": 0.0,
            "cost_usd": 0.0,
        }

    def record_query(
        self,
        query_id: str,
        method: str,
        latency_ms: float,
        drift_detected: bool,
        query_type: str = "unknown",
        parse_success: bool = True,
        llm_calls: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> QueryMetrics:
        """쿼리 처리 결과 기록"""
        cost = self._estimate_cost(input_tokens, output_tokens)

        metrics = QueryMetrics(
            query_id=query_id,
            timestamp=datetime.now(),
            method=method,
            query_type=query_type,
            latency_ms=latency_ms,
            drift_detected=drift_detected,
            parse_success=parse_success,
            llm_calls=llm_calls,
            llm_cost_usd=cost,
        )

        with self._lock:
            self._queries[query_id] = metrics
            self._counters["total"] += 1
            self._totals["latency_ms"] += latency_ms
            self._totals["cost_usd"] += cost

            if method == "rule_based":
                self._counters["rule_based"] += 1
            else:
                self._counters["llm_used"] += 1

            if drift_detected:
                self._counters["drift"] += 1

            if parse_success:
                self._counters["parse_success"] += 1

            # 쿼리 타입별 카운트
            if query_type in self._query_types:
                self._query_types[query_type] += 1
            else:
                self._query_types["unknown"] += 1

        return metrics

    def _estimate_cost(self, input_tokens: int, output_tokens: int) -> float:
        """LLM 비용 추정"""
        input_cost = (input_tokens / 1000) * self.COST_PER_1K_INPUT_TOKENS
        output_cost = (output_tokens / 1000) * self.COST_PER_1K_OUTPUT_TOKENS
        return input_cost + output_cost

    def get_summary(self) -> MetricsSummary:
        """집계 메트릭 요약 반환"""
        with self._lock:
            total = self._counters["total"]
            return MetricsSummary(
                total_queries=total,
                rule_based_count=self._counters["rule_based"],
                llm_used_count=self._counters["llm_used"],
                drift_count=self._counters["drift"],
                drift_ratio=self._counters["drift"] / total if total > 0 else 0.0,
                total_latency_ms=self._totals["latency_ms"],
                avg_latency_ms=self._totals["latency_ms"] / total if total > 0 else 0.0,
                total_cost_usd=self._totals["cost_usd"],
                query_type_counts=dict(self._query_types),
                parse_success_ratio=self._counters["parse_success"] / total if total > 0 else 0.0,
            )


_collector: Optional[MetricsCollector] = None


def get_metrics_collector() -> MetricsCollector:
    """메트릭 수집기 싱글톤 반환"""
    global _collector
    if _collector is None:
        _collector = MetricsCollector()
    return _collector

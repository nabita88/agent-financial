"""
AgentState definition for LangGraph workflow

Updated: 2024-12 - Added Writer/Checker integration fields
Updated: 2024-12 - 1선 방어 리팩터링: llm_conditions 필드 추가
"""
from typing import TypedDict, Optional, List, Dict, Any


class AgentState(TypedDict, total=False):
    # ═══════════════════════════════════════════════════════════
    # Common fields
    # ═══════════════════════════════════════════════════════════
    query: str                          # Current query (may be rewritten)
    original_query: str                 # [NEW] Original user input (never changes)
    task_route: str                     # "route_to_task_1", "route_to_task_2", etc.
    result: str                         # Final result
    llm: Any                            # LLM instance

    # ═══════════════════════════════════════════════════════════
    # Writer/Checker Integration (queryfInit.md 섹션 7)
    # ═══════════════════════════════════════════════════════════
    agent_query: Optional[str]          # Writer가 생성한 검색용 쿼리
    primary_query: str                  # [NEW] Writer의 primary (원본 유지)
    expanded_query: str                 # [NEW] Writer의 expanded (확장)
    query_type: str                     # [NEW] info | condition | navigation | concept
    used_agent_query: bool              # agent_query 사용 여부
    checker_judgement: str              # [NEW] "OK" | "NOT_OK"

    # ═══════════════════════════════════════════════════════════
    # 1선 방어: LLM 부가 조건 (Parameter Injection 리팩터링)
    # ═══════════════════════════════════════════════════════════
    llm_conditions: Optional[Dict[str, Any]]
    # 예시: {"columns":["close_price","volume"],"market_filter":"KOSPI","sort_by":"change_rate","sort_order":"desc","limit":10}
    # - LLM은 날짜/종목 값을 절대 결정하지 않음
    # - columns/market_filter/sort_by 등 '부가 조건'만 포함
    # - tasks.py에서 canonical_params와 병합하여 사용

    # ═══════════════════════════════════════════════════════════
    # Drift Detection (queryfInit.md 섹션 4)
    # ═══════════════════════════════════════════════════════════
    drift_detected: bool
    drift_reasons: List[str]
    similarity_score: float
    missing_tokens: Dict[str, List[str]]  # [NEW] 누락된 토큰 정보

    # ═══════════════════════════════════════════════════════════
    # Safe Search Results (queryfInit.md 섹션 3)
    # ═══════════════════════════════════════════════════════════
    search_results: List[Dict[str, Any]]
    user_docs_count: int
    agent_docs_count: int
    merged_docs_count: int

    # ═══════════════════════════════════════════════════════════
    # Task 1-3 fields
    # ═══════════════════════════════════════════════════════════
    llm_plan: Dict[str, Any]            # LLM generated JSON plan
    generated_answer: str               # SQL execution result
    description: str                    # Error description
    data_status: str                    # "not_found" for valid queries with no DB row
    requested_date: str                 # Requested market-data date
    latest_available_date: Optional[str]  # Latest date available in the relevant DB scope

    # ═══════════════════════════════════════════════════════════
    # Task 4 fields (Ambiguity Resolution)
    # ═══════════════════════════════════════════════════════════
    sub_route: str                      # "Rewriting" | "Clarify"
    turn_count: int                     # Rewrite count (max 2)
    rewritten_query: str                # Rewritten query

    # ═══════════════════════════════════════════════════════════
    # Task 5 fields (Risk Alert - PTPRA)
    # ═══════════════════════════════════════════════════════════
    transaction_records: List[Dict]
    my_data: Dict[str, Any]
    identified_risk_pattern: Dict[str, Any]
    screenshot_image_path: str

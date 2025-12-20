"""
Task executors for LangGraph workflow

Updated: 2024-12 - Added SafeSearch integration
Updated: 2024-12 - Added DEBUG_TRACE support
Updated: 2024-12 - 1선 방어: Parameter Injection Enforcement
  - canonical_params extraction via parse_canonical_params
  - SQL validation via sql_guard
  - Forced parameter binding
  - SafeSearch fallback on violation
"""
import re
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from .state import AgentState
from .query_parser import QueryParser
from .company_resolver import get_company_extractor
from .safe_search import create_safe_searcher
from .trace import get_current_trace, trace_sql, trace_filter
from database.connection import get_db_session
from database.repository import (
    StockDailyViewRepository,
    MarketIndicesRepository,
    StockPeerGroupsRepository,
)
from lastsa.company_extractor import FinalCompanyExtractor
from lastsa.company_extractor.modules.aliases import alias_occurs_in_text, replace_alias_in_text
from services.stock_filter import filter_special_stocks
from graph.agents import sanitize_conditions, ALLOWED_COLUMNS, ALLOWED_SORT_COLUMNS
from graph.sql_debugger import get_sql_debugger, DebugResult
from graph.config import get_config
from graph.self_consistency_voter import get_self_consistency_voter, VoteResult
from services.execution_validator import get_execution_validator, ValidationResult
from services.data_availability import build_no_data_state
from .patterns import detect_unsupported_repository_query


def _topic_particle(word: str) -> str:
    """Return the Korean topic particle (은/는) for a display label."""
    if not word:
        return "는"
    last = word[-1]
    code = ord(last)
    if 0xAC00 <= code <= 0xD7A3:
        return "은" if (code - 0xAC00) % 28 else "는"
    return "은" if last.isdigit() else "는"


class TaskExecutor(ABC):
    """Base class for task executors

    1선 방어 (Parameter Injection Enforcement):
    - parse_canonical_params()로 original_query에서 날짜/종목코드 추출
    - 날짜/종목 파라미터는 규칙 기반으로 고정
    - 검색 실패 시 SafeSearch fallback 동작

    1선 방어 리팩터링 (2024-12):
    - LLM은 부가 조건(columns/market_filter/sort_by)만 반환
    - 날짜/종목은 canonical_params 고정
    - llm_conditions는 '옵션'으로만 적용
    """

    def __init__(self):
        self.parser = QueryParser()
        self.safe_searcher = create_safe_searcher()

    @property
    def company_extractor(self) -> FinalCompanyExtractor:
        return get_company_extractor()

    @abstractmethod
    def execute(self, state: AgentState) -> Dict[str, Any]:
        """Execute the task and return a partial graph-state update."""

    def _get_canonical_params(self, query: str) -> Dict[str, Any]:
        """
        [1선 방어] original_query에서 canonical params 추출

        Returns:
            {
                'trade_date': 'YYYY-MM-DD' or None,
                'start_date': 'YYYY-MM-DD' or None,
                'end_date': 'YYYY-MM-DD' or None,
                'stock_code': '005930' or None,
                'stock_codes': ['...', '...'] or None,
                'stock_name': '삼성전자' or None,
                'stock_names': ['...', '...'] or None,
                'market': 'KOSPI' | 'KOSDAQ' or None,
                'index_code': 'KOSPI' | 'KOSDAQ' or None,
            }
        """
        return self.parser.parse_canonical_params(query)

    def _get_llm_conditions(self, state: AgentState) -> Dict[str, Any]:
        """
        [1선 방어] state에서 llm_conditions 추출

        Returns:
            llm_conditions dict (없으면 빈 dict)
        """
        return state.get("llm_conditions") or {}

    def _sanitize_llm_conditions(self, conditions: Dict[str, Any]) -> Dict[str, Any]:
        """
        [1선 방어] LLM 조건을 한 번 더 검증 (tasks.py 레벨 방어)

        agents.py의 sanitize_conditions와 동일 정책 재적용:
        - 금지 키(날짜/종목) 제거
        - 화이트리스트 검증
        """
        return sanitize_conditions(conditions)

    def _filter_columns(
        self,
        data: Dict[str, Any],
        columns: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        [1선 방어] llm_conditions.columns 기반 응답 필터링

        Args:
            data: 원본 데이터 dict
            columns: 표시할 컬럼 리스트 (None이면 전체)

        Returns:
            필터링된 데이터 dict
        """
        if not columns:
            return data

        # 화이트리스트 검증
        valid_columns = [c for c in columns if c in ALLOWED_COLUMNS]
        if not valid_columns:
            return data

        # 필수 컬럼 항상 포함
        essential = {"stock_name", "stock_code"}
        valid_columns = list(set(valid_columns) | essential)

        return {k: v for k, v in data.items() if k in valid_columns}

    def _apply_sort(
        self,
        results: List[Dict[str, Any]],
        sort_by: Optional[str] = None,
        sort_order: str = "desc"
    ) -> List[Dict[str, Any]]:
        """
        [1선 방어] llm_conditions.sort_by 기반 결과 정렬

        Args:
            results: 결과 리스트
            sort_by: 정렬 기준 컬럼
            sort_order: "asc" 또는 "desc"

        Returns:
            정렬된 결과 리스트
        """
        if not sort_by or sort_by not in ALLOWED_SORT_COLUMNS:
            return results

        if not results:
            return results

        reverse = sort_order.lower() != "asc"

        try:
            return sorted(
                results,
                key=lambda x: x.get(sort_by, 0) or 0,
                reverse=reverse
            )
        except (TypeError, ValueError):
            return results

    def _try_self_debug(
        self,
        question: str,
        failed_sql: str,
        error: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> Optional[DebugResult]:
        """
        [Self-Debugging] SQL 오류 시 LLM 자동 수정 시도

        TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
        - SQL 실행 오류 시 LLM에게 수정 요청
        - 최대 2회 재시도
        - 성공 시 수정된 결과 반환
        - 실패 시 None 반환 (기존 fallback 사용)

        Args:
            question: 원본 사용자 질문
            failed_sql: 실패한 SQL
            error: 오류 메시지
            task_type: Task 유형 ("task1", "task2", etc.)
            canonical_params: 실행 시 사용할 파라미터

        Returns:
            DebugResult if successful, None if failed or disabled
        """
        config = get_config()

        # 비활성화 시 스킵
        if not config.sql_self_debug_enabled:
            return None

        # Self-debugging 시도
        debugger = get_sql_debugger()
        if not debugger.is_enabled():
            return None

        result = debugger.debug_and_fix(
            question=question,
            sql=failed_sql,
            error=error,
            task_type=task_type,
            canonical_params=canonical_params,
        )

        if result.success:
            return result

        return None

    def _build_debug_response(
        self,
        debug_result: DebugResult,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Self-debugging 성공 시 응답 빌드"""
        results = debug_result.results

        if results:
            return {
                "generated_answer": str(results[0]) if len(results) == 1 else f"{len(results)}건 조회됨",
                "result": f"Self-debugging 성공: {len(results)}건 조회됨",
                "search_results": results,
                "llm_plan": {"task_type": task_type},
                "self_debug_used": True,
                "self_debug_attempts": debug_result.total_attempts,
                "self_debug_sql": debug_result.final_sql,
            }
        else:
            return {
                "generated_answer": "조건에 맞는 데이터 없음",
                "result": "조건에 맞는 데이터가 없습니다.",
                "self_debug_used": True,
                "self_debug_attempts": debug_result.total_attempts,
            }

    def _validate_execution_result(
        self,
        question: str,
        results: List[Dict[str, Any]],
        task_type: str,
        expected_columns: Optional[set] = None,
        sql: Optional[str] = None,
    ) -> ValidationResult:
        """
        [실행 기반 검증] SQL 실행 결과 검증

        TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
        - 빈 결과셋 검증
        - 필수 컬럼 존재 확인
        - NULL 비율 검사
        - 값 범위 검증 (금융 도메인)
        - 결과 형태 검증 (단일 vs 리스트)
        - 질문 의도와 결과 일치성 검사

        Args:
            question: 원본 사용자 질문
            results: SQL 실행 결과 리스트
            task_type: Task 유형 ("task1", "task2", etc.)
            expected_columns: 기대 컬럼 집합 (옵션)
            sql: 실행된 SQL (옵션, 추가 분석용)

        Returns:
            ValidationResult with is_valid, issues, warnings_count, errors_count
        """
        validator = get_execution_validator()
        return validator.validate(
            question=question,
            results=results,
            task_type=task_type,
            expected_columns=expected_columns,
            sql=sql,
        )

    def _add_validation_to_response(
        self,
        response: Dict[str, Any],
        validation_result: ValidationResult,
    ) -> Dict[str, Any]:
        """검증 결과를 응답에 추가"""
        response["execution_validation"] = {
            "is_valid": validation_result.is_valid,
            "warnings_count": validation_result.warnings_count,
            "errors_count": validation_result.errors_count,
            "checked_rules": validation_result.checked_rules,
        }

        # 이슈가 있으면 상세 정보 추가
        if validation_result.issues:
            response["execution_validation"]["issues"] = [
                {
                    "code": issue.code,
                    "message": issue.message,
                    "severity": issue.severity.value,
                }
                for issue in validation_result.issues
            ]

        return response

    def _try_self_consistency(
        self,
        question: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> Optional[VoteResult]:
        """
        [Self-Consistency] 다중 SQL 후보 생성 및 투표

        TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
        - 8-16개 SQL 후보 생성 (높은 temperature)
        - 실행 결과로 그룹화
        - 가장 일관된 결과 선택
        - 최소 동의 조건 충족 시에만 성공

        Args:
            question: 원본 사용자 질문
            task_type: Task 유형 ("task1", "task2", etc.)
            canonical_params: 실행 시 사용할 파라미터

        Returns:
            VoteResult if successful, None if failed or disabled
        """
        config = get_config()

        # 비활성화 시 스킵
        if not config.self_consistency_enabled:
            return None

        # Self-consistency 시도
        voter = get_self_consistency_voter()
        if not voter.is_enabled():
            return None

        result = voter.vote(
            question=question,
            task_type=task_type,
            canonical_params=canonical_params,
        )

        if result.success:
            return result

        return None

    def _build_consistency_response(
        self,
        vote_result: VoteResult,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Self-consistency 성공 시 응답 빌드"""
        results = vote_result.results

        if results:
            return {
                "generated_answer": str(results[0]) if len(results) == 1 else f"{len(results)}건 조회됨",
                "result": f"Self-consistency 성공: {len(results)}건 조회됨 (동의율 {vote_result.agreement_ratio:.0%})",
                "search_results": results,
                "llm_plan": {"task_type": task_type},
                "self_consistency_used": True,
                "self_consistency_stats": {
                    "agreement_ratio": vote_result.agreement_ratio,
                    "winning_group_size": vote_result.winning_group_size,
                    "total_candidates": vote_result.total_candidates,
                    "executed_candidates": vote_result.executed_candidates,
                },
                "self_consistency_sql": vote_result.selected_sql,
            }
        else:
            return {
                "generated_answer": "조건에 맞는 데이터 없음",
                "result": "조건에 맞는 데이터가 없습니다.",
                "self_consistency_used": True,
                "self_consistency_stats": vote_result.to_dict(),
            }


class Task1Executor(TaskExecutor):
    """Task 1: one stock, one date, one requested market metric."""

    METRIC_META = {
        "open_price": ("시가", "원"),
        "high_price": ("고가", "원"),
        "low_price": ("저가", "원"),
        "close_price": ("종가", "원"),
        "volume": ("거래량", "주"),
        "change_rate": ("등락률", "%"),
    }

    @classmethod
    def _format_metric(cls, metric: str, value: Any) -> tuple[str, str]:
        label, unit = cls.METRIC_META.get(metric, cls.METRIC_META["close_price"])
        if metric == "change_rate":
            return label, f"{float(value):+.2f}{unit}"
        return label, f"{int(value):,}{unit}"

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        parsed = self.parser.parse_query(query)
        canonical_params = self._get_canonical_params(query)
        llm_conditions = self._sanitize_llm_conditions(self._get_llm_conditions(state))

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                stock_candidates=[parsed.get("stock_name")] if parsed.get("stock_name") else [],
                dates=[parsed.get("date")] if parsed.get("date") else [],
                raw_parsed=parsed,
                canonical_params=canonical_params,
            )

        stock_name = canonical_params.get("stock_name") or parsed.get("stock_name")
        target_date = canonical_params.get("trade_date") or parsed.get("date")
        metric = parsed.get("price_metric") or canonical_params.get("metric") or "close_price"
        if metric not in self.METRIC_META:
            metric = "close_price"

        if not stock_name:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "종목명을 찾을 수 없습니다.",
                "result": "종목명을 명시해주세요.",
            }
        if not target_date:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "날짜를 찾을 수 없습니다.",
                "result": "날짜를 명시해주세요.",
            }

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                data = repo.get_stock_by_date(stock_name=stock_name, target_date=target_date)
                trace_sql(
                    method_name="get_stock_by_date",
                    parameters={"stock_name": stock_name, "target_date": target_date, "metric": metric},
                    row_count=1 if data else 0,
                    table_or_view="v_stock_daily",
                )

                if not data:
                    latest_date = repo.get_latest_trade_date(stock_name=stock_name) or repo.get_latest_trade_date()
                    return build_no_data_state(
                        subject=stock_name,
                        requested_date=target_date,
                        latest_available_date=latest_date,
                        extra={
                            "llm_plan": {
                                "task_type": "PRICE_INQUIRY",
                                "stock_name": stock_name,
                                "target_date": target_date,
                                "metric": metric,
                            }
                        },
                    )

                value = data.get(metric)
                if value is None:
                    label = self.METRIC_META[metric][0]
                    return {
                        "generated_answer": "데이터 없음",
                        "result": f"{stock_name}의 {target_date} {label} 데이터가 없습니다.",
                    }

                label, formatted = self._format_metric(metric, value)

                # Optional display columns are allowed to enrich the answer,
                # but never alter the canonical stock/date lookup.  This keeps
                # the original parameter-injection contract while supporting
                # the existing debug/portfolio tests.
                display_metrics: List[str] = [metric]
                # In the full graph the writer may attach a default
                # ``close_price`` display column.  Do not let that default
                # pollute a user's explicit single-metric answer.  Direct
                # executor calls (used by the low-level contract tests) may
                # still request extra display columns intentionally.
                if "original_query" not in state:
                    for column in llm_conditions.get("columns", []):
                        if column in self.METRIC_META and column not in display_metrics:
                            display_metrics.append(column)

                display_parts: List[str] = []
                for display_metric in display_metrics:
                    display_value = data.get(display_metric)
                    if display_value is None:
                        continue
                    display_label, display_formatted = self._format_metric(
                        display_metric, display_value
                    )
                    display_parts.append(f"{display_label} {display_formatted}")

                if len(display_parts) == 1:
                    result_text = (
                        f"{stock_name}의 {target_date} {label}{_topic_particle(label)} "
                        f"{formatted}입니다."
                    )
                else:
                    result_text = (
                        f"{stock_name}의 {target_date} 조회 결과는 "
                        f"{', '.join(display_parts)}입니다."
                    )
                validation_result = self._validate_execution_result(
                    question=query,
                    results=[data],
                    task_type="task1",
                    expected_columns={metric},
                )
                response = {
                    "generated_answer": formatted,
                    "result": result_text,
                    "llm_plan": {
                        "task_type": "PRICE_INQUIRY",
                        "stock_name": stock_name,
                        "target_date": target_date,
                        "metric": metric,
                    },
                    "canonical_params_used": True,
                    "param_injection_mode": "conditions_only",
                    "llm_conditions_used": llm_conditions,
                }
                return self._add_validation_to_response(response, validation_result)
        except Exception as exc:
            debug_result = self._try_self_debug(
                question=query,
                failed_sql="SELECT * FROM v_stock_daily WHERE stock_name = :stock_name AND trade_date = :trade_date",
                error=str(exc),
                task_type="task1",
                canonical_params=canonical_params,
            )
            if debug_result and debug_result.success:
                return self._build_debug_response(debug_result, "PRICE_INQUIRY", canonical_params)
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(exc),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }


class Task2Executor(TaskExecutor):
    """Task 2: Condition-based Search

    [1선 방어] canonical_params 사용:
    - original_query에서 trade_date, market 추출
    - 직접 repository 호출로 안전한 쿼리 실행

    [1선 방어 리팩터링]:
    - llm_conditions.market_filter로 시장 필터 추가 적용
    - llm_conditions.sort_by로 결과 정렬
    - llm_conditions.columns로 응답 컬럼 선택
    - llm_conditions.limit로 결과 개수 제한
    """

    # =========================================================================
    # 확장된 키워드 패턴: 전일 대비 거래량 표현
    # =========================================================================
    # "전날", "전일", "전일비", "전일대비", "전거래일대비", "어제대비", "어제비" 등
    PREV_DAY_KEYWORDS = [
        "전날", "전일", "전일비", "전일대비", "전거래일대비",
        "어제대비", "어제비", "직전일대비", "직전대비",
    ]

    def _has_prev_day_keyword(self, query: str) -> bool:
        """전일 대비 관련 키워드가 포함되어 있는지 확인"""
        return any(kw in query for kw in self.PREV_DAY_KEYWORDS)


    def _preprocess_query(self, query: str) -> str:
        """Normalize supported Task-2 synonyms without inventing thresholds."""
        import re
        result = query
        result = re.sub(r'마감가', '종가', result)
        result = re.sub(r'마감\s*(기준|시|때)', r'종가 \1', result)
        result = re.sub(r'(상승률|수익률|변동률)', '등락률', result)

        # Natural positive/negative change expressions.
        result = re.sub(
            r'(\d+(?:\.\d+)?)\s*%\s*(?:넘게|초과|이상)?\s*'
            r'(?:오른|올랐(?:어|다)?|오르고|올라(?:서|간|간\s*종목)?|상승한|상승(?:했고|하고|한)?)',
            r'등락률 \1% 이상',
            result,
        )
        result = re.sub(
            r'(\d+(?:\.\d+)?)\s*%\s*(?:넘게|초과|이상)?\s*'
            r'(?:내린|떨어진|하락한|내리고|떨어지고|하락(?:했고|하고|한)?)',
            r'등락률 -\1% 이하',
            result,
        )
        return result

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        # 쿼리 전처리: 마감가/마감 -> 종가 변환
        query = self._preprocess_query(query)
        parsed = self.parser.parse_query(query)

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        vague_surge = any(word in query for word in ("급증", "폭증", "폭발", "터짐", "터진"))
        has_explicit_surge_threshold = bool(
            re.search(r'\d+(?:\.\d+)?\s*(?:%|배)', query)
            or parsed.get("volume_ma_condition")
        )
        if "거래량" in query and vague_surge and not has_explicit_surge_threshold:
            return {
                "generated_answer": "추가 기준 필요",
                "result": "거래량 급증 기준을 전일 대비 몇 배 또는 몇 %로 설정할까요?",
            }

        # [1선 방어] canonical params 추출
        canonical_params = self._get_canonical_params(query)

        # [1선 방어 리팩터링] llm_conditions 추출 및 재검증
        llm_conditions = self._sanitize_llm_conditions(self._get_llm_conditions(state))

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                dates=[parsed.get("date")] if parsed.get("date") else [],
                market=parsed.get("market"),
                price_range=parsed.get("price_range"),
                percentages=[{"op": p[0], "value": p[1]} for p in parsed.get("percentages", [])],
                volume=parsed.get("volume"),
                raw_parsed=parsed,
                canonical_params=canonical_params
            )

        # [1선 방어] canonical_params 우선 사용 (fallback: parsed)
        target_date = canonical_params.get("trade_date") or parsed.get("date")
        if not target_date:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "날짜를 찾을 수 없습니다.",
                "result": "날짜를 명시해주세요.",
            }

        # [1선 방어] market도 canonical_params 우선 사용
        # llm_conditions.market_filter는 보조로만 사용
        market = canonical_params.get("market") or parsed.get("market")
        if not market and llm_conditions.get("market_filter"):
            market = llm_conditions.get("market_filter")

        percentages = parsed.get("percentages", [])
        volume = parsed.get("volume")
        volume_condition = parsed.get("volume_condition")
        price_range = parsed.get("price_range", {})

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                results = []

                # Check for complex conditions (price change + volume change)
                # Detect volume change pattern: "거래량이 전날대비 N% 이상 증가"
                # 확장된 전일 대비 키워드 지원
                has_prev_day = self._has_prev_day_keyword(query)
                volume_change_match = self._extract_volume_change(query) if has_prev_day else 0
                has_volume_change = "거래량" in query and has_prev_day and volume_change_match

                if "등락률" in query and has_volume_change and percentages:
                    # Complex: price change + volume change percentage
                    price_change = percentages[0][1] if percentages else 0
                    results = repo.get_complex_condition_stocks(
                        target_date=target_date,
                        price_change_rate=price_change,
                        volume_change_rate=volume_change_match,
                        market=market
                    )
                    trace_sql(
                        method_name="get_complex_condition_stocks",
                        parameters={"target_date": target_date, "price_change_rate": price_change,
                                    "volume_change_rate": volume_change_match, "market": market},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )
                elif "등락률" in query and "거래량" in query and percentages and volume:
                    # Complex: price change + absolute volume
                    price_change = percentages[0][1] if percentages else 0
                    volume_change_val = self._extract_volume_change(query)
                    if volume_change_val:
                        results = repo.get_complex_condition_stocks(
                            target_date=target_date,
                            price_change_rate=price_change,
                            volume_change_rate=volume_change_val,
                            market=market
                        )
                        trace_sql(
                            method_name="get_complex_condition_stocks",
                            parameters={"target_date": target_date, "price_change_rate": price_change,
                                        "volume_change_rate": volume_change_val, "market": market},
                            row_count=len(results),
                            table_or_view="stock_daily_view"
                        )

                # Price change condition
                elif "등락률" in query and percentages:
                    operator, value = percentages[0]
                    results = repo.get_stocks_by_price_change(
                        target_date=target_date,
                        change_rate=value,
                        operator=operator,
                        market=market
                    )
                    trace_sql(
                        method_name="get_stocks_by_price_change",
                        parameters={"target_date": target_date, "change_rate": value,
                                    "operator": operator, "market": market},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )

                # Volume condition (absolute)
                elif volume_condition and not has_prev_day:
                    results = repo.get_stocks_by_volume(
                        target_date=target_date,
                        volume=volume_condition["value"],
                        operator=volume_condition["operator"],
                        market=market,
                    )
                    trace_sql(
                        method_name="get_stocks_by_volume",
                        parameters={
                            "target_date": target_date,
                            "volume": volume_condition["value"],
                            "operator": volume_condition["operator"],
                            "market": market,
                        },
                        row_count=len(results),
                        table_or_view="v_stock_daily",
                    )

                # Volume change condition (전일 대비 키워드 확장)
                elif "거래량" in query and has_prev_day:
                    volume_change = self._extract_volume_change(query)
                    if volume_change:
                        results = repo.get_stocks_by_volume_change(
                            target_date=target_date,
                            change_rate=volume_change,
                            market=market
                        )
                        trace_sql(
                            method_name="get_stocks_by_volume_change",
                            parameters={"target_date": target_date, "change_rate": volume_change, "market": market},
                            row_count=len(results),
                            table_or_view="stock_daily_view"
                        )

                # Volume vs MA condition (N일 평균 대비)
                # 예: "20일 평균 대비 20% 이상 급증"
                elif parsed.get("volume_ma_condition"):
                    volume_ma_cond = parsed["volume_ma_condition"]
                    ma_days = volume_ma_cond.get("ma_days", 20)
                    threshold_pct = volume_ma_cond.get("threshold_pct", 20.0)
                    results = repo.get_stocks_by_volume_vs_ma(
                        target_date=target_date,
                        ma_days=ma_days,
                        threshold_pct=threshold_pct,
                        market=market
                    )
                    trace_sql(
                        method_name="get_stocks_by_volume_vs_ma",
                        parameters={
                            "target_date": target_date,
                            "ma_days": ma_days,
                            "threshold_pct": threshold_pct,
                            "market": market
                        },
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )

                # Close price range condition
                elif price_range.get("min") or price_range.get("max"):
                    min_price = price_range.get("min", 0)
                    max_price = price_range.get("max", float('inf'))
                    results = repo.get_stocks_by_close_price_range(
                        target_date=target_date,
                        min_price=min_price,
                        max_price=max_price,
                        market=market
                    )
                    trace_sql(
                        method_name="get_stocks_by_close_price_range",
                        parameters={"target_date": target_date, "min_price": min_price,
                                    "max_price": max_price, "market": market},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )

                # Apply SPAC/ETF/Fund filter (Category C(P5))
                if results:
                    filtered_results = filter_special_stocks(results, exclude_special=True)
                    trace_filter(
                        step_name="StockTypeFilter",
                        before_count=len(results),
                        after_count=len(filtered_results),
                        filter_reason="SPAC/ETF/ETN/REIT/Fund exclusion"
                    )
                    results = filtered_results

                # [1선 방어 리팩터링] llm_conditions 적용
                if results:
                    # sort_by 적용
                    sort_by = llm_conditions.get("sort_by")
                    sort_order = llm_conditions.get("sort_order", "desc")
                    if sort_by:
                        results = self._apply_sort(results, sort_by, sort_order)

                    # limit 적용
                    limit = llm_conditions.get("limit") or parsed.get("explicit_limit")
                    if limit and isinstance(limit, int) and limit > 0:
                        results = results[:limit]

                    # columns 적용 (응답 필터링)
                    columns = llm_conditions.get("columns")
                    if columns:
                        results = [self._filter_columns(r, columns) for r in results]

                    # [실행 기반 검증] 결과 검증
                    validation_result = self._validate_execution_result(
                        question=query,
                        results=results,
                        task_type="task2",
                        expected_columns={"stock_name"},
                    )

                    stock_names = [r.get("stock_name", "") for r in results]
                    response = {
                        "generated_answer": ", ".join(stock_names),
                        "result": f"조건에 맞는 종목: {', '.join(stock_names)}",
                        "search_results": results,
                        "llm_plan": {
                            "task_type": "CONDITION_SEARCH",
                            "conditions": parsed,
                        },
                        # [디버깅] 1선 방어 상태 기록
                        "canonical_params_used": True,
                        "llm_conditions_used": llm_conditions,
                        "param_injection_mode": "conditions_only",
                    }

                    # 검증 결과 추가
                    return self._add_validation_to_response(response, validation_result)
                else:
                    if not repo.has_data_for_date(target_date, market=market):
                        latest_date = repo.get_latest_trade_date(market=market)
                        subject = f"{market} 시장" if market else None
                        return build_no_data_state(
                            subject=subject,
                            requested_date=target_date,
                            latest_available_date=latest_date,
                            extra={
                                "llm_plan": {
                                    "task_type": "CONDITION_SEARCH",
                                    "conditions": parsed,
                                },
                            },
                        )
                    return {
                        "generated_answer": "조건에 맞는 종목 없음",
                        "result": "조건에 맞는 종목이 없습니다.",
                    }

        except Exception as e:
            # [Self-Debugging] SQL 오류 시 자동 수정 시도
            failed_sql = f"SELECT * FROM v_stock_daily WHERE trade_date = :trade_date"
            debug_result = self._try_self_debug(
                question=query,
                failed_sql=failed_sql,
                error=str(e),
                task_type="task2",
                canonical_params=canonical_params,
            )

            if debug_result and debug_result.success:
                return self._build_debug_response(debug_result, "CONDITION_SEARCH", canonical_params)

            # [Self-Consistency] Self-Debugging 실패 시 다중 후보 투표 시도
            vote_result = self._try_self_consistency(
                question=query,
                task_type="task2",
                canonical_params=canonical_params,
            )

            if vote_result and vote_result.success:
                return self._build_consistency_response(vote_result, "CONDITION_SEARCH", canonical_params)

            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }

    def _extract_volume_change(self, query: str) -> float:
        """Extract volume change percentage from query

        Supports various expressions:
        - N% 이상 증가: 300% -> 300
        - N배 (이상): 3배 -> 200 (3-1=2, 200%)
        - 폭증/폭발/급증/터짐: 기본 200% (2배 이상)

        Examples:
            "거래량 3배 이상" -> 200.0 (300% - 100%)
            "거래량 1.5배 터진" -> 50.0 (150% - 100%)
            "거래량 200% 증가" -> 200.0
            "거래량 폭증" -> 200.0 (기본 3배)
        """
        import re

        # Pattern 1: N% 이상 증가 (직접 퍼센트)
        pct_match = re.search(r'(\d+(?:\.\d+)?)\s*%\s*(?:이상\s*)?(?:증가|뛴|폭발|폭증)', query)
        if pct_match:
            return float(pct_match.group(1))

        # Pattern 2: N배 (이상) -> (N-1)*100%
        # 3배 -> 200%, 2배 -> 100%, 1.5배 -> 50%
        mult_match = re.search(r'(\d+(?:\.\d+)?)\s*배\s*(?:이상)?', query)
        if mult_match:
            multiplier = float(mult_match.group(1))
            # N배 = (N-1)*100% 증가 (예: 3배 = 원래의 3배 = 200% 증가)
            return (multiplier - 1) * 100

        # No numeric threshold means ambiguity; execute() returns a clarification.
        if any(keyword in query for keyword in ("폭증", "급증", "폭발", "터짐", "터진")):
            # Backward-compatible helper behavior.  ``execute`` intercepts
            # these vague expressions first and asks the user for a threshold,
            # so this default is never silently applied to a public request.
            return 200.0
        return 0


class Task3Executor(TaskExecutor):
    """Task 3: Technical Analysis

    Supports:
    1. Single date signal detection (e.g., "오늘 골든크로스 종목")
    2. Date range cross count (e.g., "삼성전자 2024-06-01부터 2025-06-30까지 골든크로스 몇 번?")
    3. Date range signal list (e.g., "2024-12-09부터 2025-01-08까지 데드크로스 발생한 종목")
    """

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        parsed = self.parser.parse_query(query)

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        unsupported_terms = ("볼린저", "이동평균선", "이평선 상향", "이평선 하향", "MA20 돌파", "ma20 돌파")
        if any(term.lower() in query.lower() for term in unsupported_terms) and not parsed.get("signal_type"):
            return {
                "generated_answer": "지원하지 않는 기술지표",
                "result": "현재 데모에서는 RSI, 골든크로스, 데드크로스만 지원합니다.",
            }

        # Check for cross count query (priority)
        cross_count = parsed.get("cross_count", {})
        if cross_count.get("is_cross_count"):
            return self._handle_cross_count_query(parsed, cross_count)

        # Check for date range signal list query
        date_range = parsed.get("date_range")
        signal_type = parsed.get("signal_type")
        if date_range and signal_type in ("GOLDEN_CROSS", "DEAD_CROSS"):
            return self._handle_date_range_signal_list(parsed, date_range, signal_type)

        # Default: single date signal detection
        return self._handle_single_date_signal(parsed)

    def _handle_cross_count_query(
        self,
        parsed: Dict[str, Any],
        cross_count: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Handle cross count query (몇 번 발생했어?)"""
        stock_name = cross_count.get("stock_name")
        date_range = cross_count.get("date_range")
        signal_type = cross_count.get("signal_type", "CROSS_INTEGRATED")

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                stock_candidates=[stock_name] if stock_name else [],
                dates=[date_range.get("start_date"), date_range.get("end_date")] if date_range else [],
                signal_type=signal_type,
                raw_parsed=parsed
            )

        # Validation
        if not stock_name:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "종목명을 찾을 수 없습니다.",
                "result": "종목명을 명시해주세요.",
            }

        if not date_range:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "기간을 찾을 수 없습니다.",
                "result": "시작일과 종료일을 명시해주세요 (예: 2024-06-01부터 2025-06-30까지).",
            }

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                result = repo.count_cross_events_in_range(
                    stock_name=stock_name,
                    start_date=date_range["start_date"],
                    end_date=date_range["end_date"],
                    signal_type=signal_type
                )

                trace_sql(
                    method_name="count_cross_events_in_range",
                    parameters={
                        "stock_name": stock_name,
                        "start_date": date_range["start_date"],
                        "end_date": date_range["end_date"],
                        "signal_type": signal_type
                    },
                    row_count=result["total_count"],
                    table_or_view="stock_daily_view"
                )

                # Format response based on signal type
                gc_count = result["golden_cross_count"]
                dc_count = result["dead_cross_count"]

                if signal_type == "CROSS_INTEGRATED":
                    if gc_count == 0 and dc_count == 0:
                        answer = "없음"
                    else:
                        answer = f"데드크로스 {dc_count}번, 골든크로스 {gc_count}번"
                elif signal_type == "GOLDEN_CROSS":
                    answer = f"{gc_count}번" if gc_count > 0 else "없음"
                else:  # DEAD_CROSS
                    answer = f"{dc_count}번" if dc_count > 0 else "없음"

                return {
                    "generated_answer": answer,
                    "result": answer,
                    "cross_count_data": result,
                    "llm_plan": {
                        "task_type": "COUNT_SIGNAL_PERIOD",
                        "signal_type": signal_type,
                        "stock_name": stock_name,
                        "start_date": date_range["start_date"],
                        "end_date": date_range["end_date"],
                    }
                }

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }

    def _handle_date_range_signal_list(
        self,
        parsed: Dict[str, Any],
        date_range: Dict[str, str],
        signal_type: str
    ) -> Dict[str, Any]:
        """Handle date range signal list query (기간 내 교차 발생 종목 리스트)"""
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                dates=[date_range.get("start_date"), date_range.get("end_date")],
                signal_type=signal_type,
                raw_parsed=parsed
            )

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                market = parsed.get("market")
                results = repo.get_cross_stocks_in_range(
                    start_date=date_range["start_date"],
                    end_date=date_range["end_date"],
                    signal_type=signal_type,
                    market=market,
                )

                trace_sql(
                    method_name="get_cross_stocks_in_range",
                    parameters={
                        "start_date": date_range["start_date"],
                        "end_date": date_range["end_date"],
                        "signal_type": signal_type
                    },
                    row_count=len(results),
                    table_or_view="stock_daily_view"
                )

                if results:
                    stock_names = [r["stock_name"] for r in results]
                    signal_desc = "골든크로스" if signal_type == "GOLDEN_CROSS" else "데드크로스"
                    return {
                        "generated_answer": ", ".join(stock_names),
                        "result": f"{signal_desc} 신호가 발생한 종목: {', '.join(stock_names)}",
                        "search_results": results,
                        "llm_plan": {
                            "task_type": "FIND_SIGNAL_PERIOD",
                            "signal_type": signal_type,
                            "start_date": date_range["start_date"],
                            "end_date": date_range["end_date"],
                        }
                    }
                else:
                    return {
                        "generated_answer": "조건에 맞는 종목 없음",
                        "result": "해당 기간에 신호가 발생한 종목이 없습니다.",
                    }

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }

    def _handle_single_date_signal(self, parsed: Dict[str, Any]) -> Dict[str, Any]:
        """Handle single date signal detection (original behavior)"""
        target_date = parsed.get("date")
        signal_type = parsed.get("signal_type")
        rsi_condition = parsed.get("rsi_condition") or {}
        market = parsed.get("market")

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                dates=[target_date] if target_date else [],
                signal_type=signal_type,
                raw_parsed=parsed
            )

        if not target_date:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "날짜를 찾을 수 없습니다.",
                "result": "날짜를 명시해주세요.",
            }

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                results = []

                if signal_type == "RSI_OVERBOUGHT":
                    threshold = float(rsi_condition.get("threshold", 70))
                    operator = rsi_condition.get("operator", ">=")
                    results = repo.get_stocks_by_rsi(
                        target_date=target_date,
                        rsi_threshold=threshold,
                        signal_type=signal_type,
                        operator=operator,
                        market=market,
                    )
                    trace_sql(
                        method_name="get_stocks_by_rsi",
                        parameters={"target_date": target_date, "rsi_threshold": threshold, "signal_type": signal_type, "operator": operator},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )
                elif signal_type == "RSI_OVERSOLD":
                    threshold = float(rsi_condition.get("threshold", 30))
                    operator = rsi_condition.get("operator", "<=")
                    results = repo.get_stocks_by_rsi(
                        target_date=target_date,
                        rsi_threshold=threshold,
                        signal_type=signal_type,
                        operator=operator,
                        market=market,
                    )
                    trace_sql(
                        method_name="get_stocks_by_rsi",
                        parameters={"target_date": target_date, "rsi_threshold": threshold, "signal_type": signal_type, "operator": operator},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )
                elif signal_type == "GOLDEN_CROSS":
                    results = repo.get_golden_cross_stocks(target_date=target_date, market=market)
                    trace_sql(
                        method_name="get_golden_cross_stocks",
                        parameters={"target_date": target_date, "market": market},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )
                elif signal_type == "DEAD_CROSS":
                    results = repo.get_dead_cross_stocks(target_date=target_date, market=market)
                    trace_sql(
                        method_name="get_dead_cross_stocks",
                        parameters={"target_date": target_date, "market": market},
                        row_count=len(results),
                        table_or_view="stock_daily_view"
                    )

                if results:
                    stock_names = [r["stock_name"] for r in results]
                    if rsi_condition and signal_type in ("RSI_OVERBOUGHT", "RSI_OVERSOLD"):
                        signal_desc = rsi_condition.get("expression", "RSI 조건")
                    else:
                        signal_desc = {
                            "RSI_OVERBOUGHT": "RSI 과매수",
                            "RSI_OVERSOLD": "RSI 과매도",
                            "GOLDEN_CROSS": "골든크로스",
                            "DEAD_CROSS": "데드크로스",
                        }.get(signal_type, signal_type)

                    return {
                        "generated_answer": ", ".join(stock_names),
                        "result": f"{signal_desc} 신호가 발생한 종목: {', '.join(stock_names)}",
                        "search_results": results,
                        "llm_plan": {
                            "task_type": "TECHNICAL_ANALYSIS",
                            "signal_type": signal_type,
                        }
                    }
                else:
                    if not repo.has_data_for_date(target_date, market=market):
                        return build_no_data_state(
                            subject=f"{market} 시장" if market else None,
                            requested_date=target_date,
                            latest_available_date=repo.get_latest_trade_date(market=market),
                            extra={
                                "llm_plan": {
                                    "task_type": "TECHNICAL_ANALYSIS",
                                    "signal_type": signal_type,
                                },
                            },
                        )
                    return {
                        "generated_answer": "조건에 맞는 종목 없음",
                        "result": "해당 신호가 발생한 종목이 없습니다.",
                    }

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }


class Task4Executor(TaskExecutor):
    """Task 4: Ambiguity Resolution"""

    # =========================================================================
    # 확장된 슬랭/은어 패턴
    # =========================================================================
    SLANG_PATTERNS = {
        # 상승 관련
        "떡상": "급등",
        "로켓": "급등",
        "불장": "상승장",
        "황소장": "상승장",
        "bull": "상승장",
        # 하락 관련
        "떡락": "급락",
        "폭락": "급락",
        "약세장": "하락장",
        "곰장": "하락장",
        "bear": "하락장",
        # 가격 제한
        "상한가": "상한가",  # 그대로 유지 (정식 용어)
        "하한가": "하한가",  # 그대로 유지 (정식 용어)
        "상따": "상한가 근접",
        "하따": "하한가 근접",
        # 매매 관련
        "물타기": "추가매수",
        "물렸다": "손실중",
        "익절": "이익실현",
        "손절": "손절매",
        "존버": "장기보유",
        # 기타
        "개미": "개인투자자",
        "세력": "기관/외인",
    }

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        turn_count = state.get("turn_count", 0)
        parsed_initial = self.parser.parse_query(query)

        if parsed_initial.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed_initial["date_error"],
                "input_error": "invalid_date",
            }

        unsupported_reason = detect_unsupported_repository_query(query)
        if unsupported_reason:
            explanations = {
                "ranking": "현재는 임계값 조건검색을 지원합니다. 예: 2025-12-12 거래량 1000만주 이상 종목",
                "market_count": "현재는 시장별 종목 수 집계를 지원하지 않습니다.",
                "name_contains": "현재는 종목명 부분문자 검색을 지원하지 않습니다.",
                "same_ohlc": "현재는 고가·저가와 종가의 동일값 비교를 지원하지 않습니다.",
                "sector_list": "현재는 섹터·업종별 종목 목록을 지원하지 않습니다.",
            }
            detail = explanations.get(unsupported_reason, "현재 사전 정의 Repository에 없는 조회입니다.")
            message = f"현재 사전 정의 Repository에서는 이 조회를 지원하지 않습니다. {detail}"
            return {
                "generated_answer": message,
                "result": message,
                "unsupported_reason": unsupported_reason,
            }

        if any(word in query for word in ("날씨", "기온", "미세먼지", "환율 아닌", "축구", "야구")):
            message = "이 금융 질의 서비스는 국내 주식 가격·조건검색·기술지표·시장지수 조회만 지원합니다."
            return {"generated_answer": message, "result": message}

        if any(word in query for word in ("추천", "매수해", "매도해", "사도 돼", "팔아도 돼")):
            message = "투자 추천이나 매수·매도 판단은 지원하지 않습니다. 날짜와 조회할 데이터 조건을 지정해 주세요."
            return {"generated_answer": message, "result": message}

        if any(word in query for word in ("떡상", "떡락", "급등", "급락")) and not re.search(r'\d+(?:\.\d+)?\s*%', query):
            message = "등락률 기준이 필요합니다. 예: 2025-12-12 등락률 7% 이상 종목"
            return {"generated_answer": message, "result": message}

        finance_terms = (
            "주가", "가격", "종가", "시가", "고가", "저가", "거래량", "등락률", "수익률",
            "RSI", "과매수", "과매도", "크로스", "코스피", "코스닥", "KOSPI", "KOSDAQ",
            "대형주", "중형주", "소형주", "시총", "시장 평균", "투자 위험", "매매 패턴",
        )
        if not parsed_initial.get("stock_name") and not any(term.lower() in query.lower() for term in finance_terms):
            message = (
                "질문이 구체적이지 않습니다. 국내 주식 종목, 날짜, 조회 지표를 포함해 주세요. "
                "예: 삼성전자 2025-12-12 종가"
            )
            return {"generated_answer": message, "result": message}

        # Trace: Task4 is ambiguity resolution
        trace = get_current_trace()

        # Check for Type 1: Stock name aliases (from FinalCompanyExtractor)
        for alias, official_name in self.company_extractor.alias_to_official.items():
            if alias_occurs_in_text(alias, query) and alias != official_name:
                # Skip if alias is a prefix of official_name and official_name already exists
                # e.g., alias='SK텔' -> official='SK텔레콤', but query already contains 'SK텔레콤'
                if official_name.startswith(alias) and official_name in query:
                    continue
                # Skip if replacing would cause duplication (alias is substring of official)
                # e.g., 'SK텔' in 'SK텔레콤' -> replacing 'SK텔' with 'SK텔레콤' in 'SK텔레콤'
                #       would produce 'SK텔레콤레콤'
                if alias in official_name:
                    # Find if this is actually a standalone alias occurrence
                    # by checking if official_name is NOT at the same position
                    idx = query.find(alias)
                    if idx >= 0:
                        # Check if official_name starts at same position
                        potential_official = query[idx:idx + len(official_name)]
                        if potential_official == official_name:
                            continue

                rewritten_query = replace_alias_in_text(query, alias, official_name)
                if trace:
                    trace_filter(
                        step_name="alias_rewrite",
                        before_count=1,
                        after_count=1,
                        filter_reason=f"Alias '{alias}' -> '{official_name}'"
                    )
                return {
                    "sub_route": "Rewriting",
                    "rewritten_query": rewritten_query,
                    "query": rewritten_query,
                    "turn_count": turn_count + 1,
                    "result": "__REWRITE_SUCCESS__",
                }

        # Check for Type 2: Slang expressions
        for slang, replacement in self.SLANG_PATTERNS.items():
            if slang in query:
                rewritten_query = query.replace(slang, replacement)
                if trace:
                    trace_filter(
                        step_name="slang_rewrite",
                        before_count=1,
                        after_count=1,
                        filter_reason=f"Slang '{slang}' -> '{replacement}'"
                    )
                return {
                    "sub_route": "Rewriting",
                    "rewritten_query": rewritten_query,
                    "query": rewritten_query,
                    "turn_count": turn_count + 1,
                    "result": "__REWRITE_SUCCESS__",
                }

        # Check for Type 3/4 ambiguity (needs clarification)
        parsed = parsed_initial

        if trace:
            trace.set_parsed(raw_parsed=parsed)

        # Type 3: Missing date
        if not parsed.get("date"):
            return {
                "sub_route": "Clarify",
                "result": "__CLARIFY__",
                "generated_answer": "어떤 날짜의 데이터를 원하시나요?",
            }

        # Type 4: Missing stock name (for price queries)
        # But DO NOT clarify if this looks like a list/condition query
        if not parsed.get("stock_name") and "종가" in query:
            # Skip CLARIFY if query contains list intent or range keywords
            # These should be handled by Task2 (condition search), not Task4
            list_intent_keywords = ["목록", "종목", "주식", "뽑아", "보여", "찾아", "리스트", "모두"]
            range_keywords = ["사이", "범위", "부터", "까지", "에서", "~"]
            condition_keywords = ["이상", "이하", "초과", "미만", "등락률", "거래량"]

            has_list_intent = any(kw in query for kw in list_intent_keywords)
            has_range = any(kw in query for kw in range_keywords)
            has_condition = any(kw in query for kw in condition_keywords)

            # Only CLARIFY if this is a true single-stock price query
            # (no list intent, no range, no conditions)
            if not has_list_intent and not has_range and not has_condition:
                return {
                    "sub_route": "Clarify",
                    "result": "__CLARIFY__",
                    "generated_answer": "어떤 종목의 종가를 원하시나요?",
                }

        # Can't resolve ambiguity. Never expose an internal control word as
        # the public result; return the user-facing explanation in both fields.
        message = "질문이 구체적이지 않습니다. 종목, 날짜, 조회 지표 또는 조건을 포함해 주세요."
        return {
            "result": message,
            "generated_answer": message,
        }


class Task5Executor(TaskExecutor):
    """Task 5: Risk Alert (PTPRA)"""

    LIFECYCLE_COEFFICIENTS = {
        (20, 40): 0.30,
        (40, 60): 0.20,
        (60, 100): 0.10,
    }

    PROFILE_LIMITS = {
        "안정형": 0.20,
        "위험중립형": 0.60,
        "공격투자형": 0.90,
    }

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        my_data = state.get("my_data", {})
        transaction_records = state.get("transaction_records", [])

        # Trace: Task5 processes risk analysis
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                raw_parsed={
                    "query": query,
                    "my_data": my_data,
                    "transaction_count": len(transaction_records)
                }
            )

        # A risk conclusion without transaction evidence is misleading.
        # The chat frontend currently sends only a natural-language query, so
        # explicitly ask for the missing input instead of reporting a false
        # "no risk detected" result.
        if not transaction_records:
            return {
                "result": (
                    "위험 분석에 필요한 거래내역이 없습니다. "
                    "거래금액과 위험등급 데이터를 제공한 뒤 다시 요청해 주세요."
                )
            }

        # Calculate personalized threshold
        age = my_data.get("age", 30)
        profile = my_data.get("investment_profile", "위험중립형")

        lifecycle_coef = self._get_lifecycle_coefficient(age)
        profile_limit = self.PROFILE_LIMITS.get(profile, 0.60)
        threshold = profile_limit * lifecycle_coef

        # Analyze risk patterns
        risk_patterns = self._analyze_risk_patterns(transaction_records, threshold)

        # Trace filter step
        if trace:
            trace_filter(
                step_name="risk_analysis",
                before_count=len(transaction_records),
                after_count=1 if risk_patterns else 0,
                filter_reason=f"threshold={threshold:.2%}, profile={profile}"
            )

        if risk_patterns:
            return {
                "identified_risk_pattern": risk_patterns,
                "result": self._generate_risk_report(risk_patterns),
            }
        else:
            return {
                "result": "위험 패턴이 감지되지 않았습니다.",
            }

    def _get_lifecycle_coefficient(self, age: int) -> float:
        for (min_age, max_age), coef in self.LIFECYCLE_COEFFICIENTS.items():
            if min_age <= age < max_age:
                return coef
        return 0.20

    def _analyze_risk_patterns(
        self, transactions: List[Dict], threshold: float
    ) -> Dict[str, Any]:
        """Analyze transaction records for risk patterns"""
        if not transactions:
            return {}

        # Simple risk analysis
        total_investment = sum(t.get("amount", 0) for t in transactions)
        high_risk_investment = sum(
            t.get("amount", 0) for t in transactions
            if t.get("risk_level", "medium") == "high"
        )

        risk_ratio = high_risk_investment / total_investment if total_investment > 0 else 0

        if risk_ratio > threshold:
            return {
                "type": "HIGH_RISK_CONCENTRATION",
                "risk_ratio": risk_ratio,
                "threshold": threshold,
                "message": f"고위험 투자 비중({risk_ratio:.1%})이 권장 임계치({threshold:.1%})를 초과했습니다.",
            }

        return {}

    def _generate_risk_report(self, risk_patterns: Dict[str, Any]) -> str:
        """Generate risk alert report"""
        return (
            f"[위험 알림]\n"
            f"패턴 유형: {risk_patterns.get('type', 'UNKNOWN')}\n"
            f"현재 비율: {risk_patterns.get('risk_ratio', 0):.1%}\n"
            f"권장 임계치: {risk_patterns.get('threshold', 0):.1%}\n"
            f"\n{risk_patterns.get('message', '')}"
        )


class Task6Executor(TaskExecutor):
    """Task 6: Compare Stocks

    Compares two stocks by a given metric (volume, market_cap, close_price, change_rate)

    [1선 방어] canonical_params 사용:
    - original_query에서 trade_date, stock_names 추출
    - 직접 repository 호출로 안전한 쿼리 실행
    """

    # Metric display names for output formatting
    METRIC_DISPLAY = {
        "volume": "거래량",
        "market_cap": "시가총액",
        "close_price": "종가",
        "change_rate": "등락률",
        "open_price": "시가",
        "high_price": "고가",
        "low_price": "저가",
    }

    # =========================================================================
    # 확장된 비교 패턴 (fallback)
    # =========================================================================
    # 기존 패턴 실패 시 사용되는 추가 패턴
    # 우선순위: 더 구체적인 패턴 먼저
    FALLBACK_COMPARE_PATTERNS = [
        # "A vs B", "A VS B"
        r'([가-힣A-Za-z0-9]+)\s*(?:vs|VS|Vs)\s*([가-힣A-Za-z0-9]+)',
        # "A랑/이랑 B ... 중/비교" (사이에 다른 단어 허용)
        r'([가-힣A-Za-z0-9]+)\s*(?:랑|이랑)\s*([가-힣A-Za-z0-9]+).*?(?:중|비교)',
        # "A랑/이랑 B" (중/비교 없어도 됨)
        r'([가-힣A-Za-z0-9]+)\s*(?:랑|이랑)\s*([가-힣A-Za-z0-9]+)',
        # "A과/와 B ... 중/비교" (사이에 다른 단어 허용)
        r'([가-힣A-Za-z0-9]+)\s*(?:과|와)\s*([가-힣A-Za-z0-9]+).*?(?:중|비교)',
        # "A과/와 B" (중/비교 없어도 됨)
        r'([가-힣A-Za-z0-9]+)\s*(?:과|와)\s*([가-힣A-Za-z0-9]+)',
        # "A, B 비교"
        r'([가-힣A-Za-z0-9]+)\s*[,，]\s*([가-힣A-Za-z0-9]+)\s*비교',
        # "A하고 B"
        r'([가-힣A-Za-z0-9]+)\s*하고\s*([가-힣A-Za-z0-9]+)',
    ]

    # 확장된 메트릭 키워드 매핑
    EXTENDED_METRIC_KEYWORDS = {
        # 거래량
        "거래": "volume",
        "거래량": "volume",
        "거래대금": "volume",
        "체결량": "volume",
        # 시가총액
        "시총": "market_cap",
        "시가총액": "market_cap",
        "시장가치": "market_cap",
        # 가격
        "종가": "close_price",
        "가격": "close_price",
        "주가": "close_price",
        "마감가": "close_price",
        "고가": "high_price",
        "저가": "low_price",
        "시가": "open_price",
        # 등락률
        "등락률": "change_rate",
        "수익률": "change_rate",
        "변동률": "change_rate",
        "상승률": "change_rate",
        "하락률": "change_rate",
    }

    def _extract_stocks_fallback(self, query: str) -> List[str]:
        """Fallback 패턴으로 종목 2개 추출"""
        import re
        for pattern in self.FALLBACK_COMPARE_PATTERNS:
            match = re.search(pattern, query)
            if match:
                candidates = [match.group(1).strip(), match.group(2).strip()]
                stock_names = []
                for candidate in candidates:
                    # 별칭을 정식명으로 변환
                    official = self.company_extractor.alias_to_official.get(candidate)
                    if official:
                        stock_names.append(official)
                    else:
                        # 가장 긴 매칭 별칭 찾기
                        best_match = None
                        best_len = 0
                        for alias, name in self.company_extractor.alias_to_official.items():
                            if candidate.startswith(alias) and len(alias) > best_len:
                                best_match = name
                                best_len = len(alias)
                        if best_match:
                            stock_names.append(best_match)
                        elif candidate:
                            stock_names.append(candidate)
                if len(stock_names) >= 2:
                    return stock_names[:2]
        return []

    def _detect_metric_extended(self, query: str) -> Optional[str]:
        """확장된 메트릭 키워드 감지"""
        for keyword, metric in self.EXTENDED_METRIC_KEYWORDS.items():
            if keyword in query:
                return metric
        return None

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        parsed = self.parser.parse_query(query)

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        # [1선 방어] canonical params 추출
        canonical_params = self._get_canonical_params(query)

        comparison = parsed.get("comparison", {})

        # Fallback: 기존 파서가 실패한 경우 확장 패턴 시도
        if not comparison.get("is_comparison") or len(comparison.get("stock_names", [])) < 2:
            fallback_stocks = self._extract_stocks_fallback(query)
            if len(fallback_stocks) >= 2:
                comparison = {
                    "is_comparison": True,
                    "stock_names": fallback_stocks,
                    "metric": self._detect_metric_extended(query),
                }

        # [1선 방어] canonical_params에서 stock_names 우선 사용
        if canonical_params.get("stock_names") and len(canonical_params.get("stock_names", [])) >= 2:
            comparison["stock_names"] = canonical_params["stock_names"]
            comparison["is_comparison"] = True

        # 메트릭도 확장 키워드로 보완
        if comparison.get("is_comparison") and not comparison.get("metric"):
            comparison["metric"] = self._detect_metric_extended(query)

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                stock_candidates=comparison.get("stock_names", []),
                dates=[parsed.get("date")] if parsed.get("date") else [],
                compare_targets=comparison.get("stock_names", []),
                compare_metric=comparison.get("metric"),
                raw_parsed=parsed,
                canonical_params=canonical_params
            )

        # Validate comparison data
        if not comparison.get("is_comparison"):
            return {
                "generated_answer": "비교 쿼리 파싱 실패",
                "description": "비교 대상 종목을 찾을 수 없습니다.",
                "result": "비교할 종목을 명시해주세요. (예: 삼성전자와 SK하이닉스 중 거래량이 더 큰 종목은?)",
            }

        stock_names = comparison.get("stock_names", [])
        if len(stock_names) < 2:
            return {
                "generated_answer": "비교 쿼리 파싱 실패",
                "description": "두 개의 종목명이 필요합니다.",
                "result": "두 개의 종목을 명시해주세요.",
            }
        if stock_names[0] == stock_names[1]:
            return {
                "generated_answer": "비교 대상 오류",
                "result": "서로 다른 두 종목을 명시해주세요.",
            }

        metric = comparison.get("metric") or "close_price"
        # [1선 방어] canonical_params 우선 사용 (fallback: parsed)
        target_date = canonical_params.get("trade_date") or parsed.get("date")

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                if not target_date:
                    target_date = repo.get_latest_common_trade_date(stock_names[:2])
                if not target_date:
                    return {
                        "generated_answer": "데이터 없음",
                        "result": f"{stock_names[0]}와 {stock_names[1]}의 공통 거래일 데이터를 찾을 수 없습니다.",
                    }
                result = repo.compare_stocks(
                    stock_name_1=stock_names[0],
                    stock_name_2=stock_names[1],
                    target_date=target_date,
                    metric=metric
                )

                # Trace SQL execution
                trace_sql(
                    method_name="compare_stocks",
                    parameters={
                        "stock_name_1": stock_names[0],
                        "stock_name_2": stock_names[1],
                        "target_date": target_date,
                        "metric": metric
                    },
                    row_count=2 if "winner" in result else 0,
                    table_or_view="v_stock_daily"
                )

                if "error" in result:
                    latest_common_date = repo.get_latest_common_trade_date(stock_names[:2])
                    if latest_common_date and latest_common_date != target_date:
                        return build_no_data_state(
                            subject=f"{stock_names[0]}와 {stock_names[1]}",
                            requested_date=target_date,
                            latest_available_date=latest_common_date,
                            extra={
                                "llm_plan": {
                                    "task_type": "COMPARISON",
                                    "stock_names": stock_names,
                                    "metric": metric,
                                    "target_date": target_date,
                                },
                            },
                        )
                    return {
                        "generated_answer": "SQL 조회 실패",
                        "description": result["error"],
                        "result": result["error"],
                    }

                # Format both values so the result is auditable, not only the winner.
                winner = result["winner"]
                metric_values = result["metric_values"]
                metric_display = self.METRIC_DISPLAY.get(metric, metric)
                value_1 = self._format_value(metric_values.get(stock_names[0]), metric)
                value_2 = self._format_value(metric_values.get(stock_names[1]), metric)

                if winner == "tie":
                    answer = f"동점 ({value_1})"
                    result_text = (
                        f"{target_date} {metric_display} 비교: {stock_names[0]} {value_1}, "
                        f"{stock_names[1]} {value_2}. 두 종목이 동일합니다."
                    )
                else:
                    answer = f"{winner}"
                    result_text = (
                        f"{target_date} {metric_display} 비교: {stock_names[0]} {value_1}, "
                        f"{stock_names[1]} {value_2}. 더 큰 값은 {winner}입니다."
                    )

                return {
                    "generated_answer": answer,
                    "result": result_text,
                    "comparison_result": result,
                    "llm_plan": {
                        "task_type": "COMPARISON",
                        "stock_names": stock_names,
                        "metric": metric,
                        "target_date": target_date,
                    }
                }

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }

    def _format_value(self, value: Any, metric: str) -> str:
        """Format value based on metric type"""
        if value is None:
            return "N/A"
        if metric == "volume":
            return f"{int(value):,}주"
        elif metric == "market_cap":
            if value >= 1_000_000_000_000:  # 1조 이상
                return f"{value / 1_000_000_000_000:.1f}조원"
            elif value >= 100_000_000:  # 1억 이상
                return f"{value / 100_000_000:.0f}억원"
            else:
                return f"{int(value):,}원"
        elif metric in ("close_price", "open_price", "high_price", "low_price"):
            return f"{int(value):,}원"
        elif metric == "change_rate":
            return f"{value:+.2f}%"
        return str(value)


class Task7Executor(TaskExecutor):
    """Task 7: Market Index Query

    Retrieves market index data (KOSPI, KOSDAQ) for a specific date.
    Uses MarketIndicesRepository for data access.

    Reference behavior:
    - "데이터 없음" when no data exists for the date
    - Format: index value with 2 decimal places
    """

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        parsed = self.parser.parse_query(query)

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        market_index = parsed.get("market_index", {})

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                dates=[market_index.get("trade_date")] if market_index.get("trade_date") else [],
                market=market_index.get("index_code"),
                raw_parsed=parsed
            )

        # Validate market index query
        if not market_index.get("is_index_query"):
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "지수 쿼리가 아닙니다.",
                "result": "지수 조회 형식이 아닙니다.",
            }

        index_code = market_index.get("index_code")
        trade_date = market_index.get("trade_date")

        if not index_code:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "지수 코드를 찾을 수 없습니다.",
                "result": "KOSPI 또는 KOSDAQ을 명시해주세요.",
            }

        try:
            with get_db_session() as session:
                repo = MarketIndicesRepository(session)
                if not trade_date:
                    trade_date = repo.get_latest_trade_date(index_code)
                if not trade_date:
                    return {
                        "generated_answer": "데이터 없음",
                        "result": f"{index_code} 지수 데이터가 없습니다.",
                    }
                result = repo.get_by_index_and_date(
                    index_code=index_code,
                    trade_date=trade_date
                )

                # Trace SQL execution
                trace_sql(
                    method_name="get_by_index_and_date",
                    parameters={
                        "index_code": index_code,
                        "trade_date": trade_date
                    },
                    row_count=1 if result else 0,
                    table_or_view="market_indices"
                )

                # Handle no data case (reference behavior)
                if not result:
                    return build_no_data_state(
                        subject=f"{index_code} 지수",
                        requested_date=trade_date,
                        latest_available_date=repo.get_latest_trade_date(index_code),
                        extra={
                            "llm_plan": {
                                "task_type": "INDEX_INQUIRY",
                                "index_code": index_code,
                                "trade_date": trade_date,
                            },
                        },
                    )

                # Format output
                close_value = result.get("close_value")
                change_rate = result.get("change_rate")

                if close_value is not None:
                    formatted_value = f"{close_value:,.2f}"
                    if change_rate is not None:
                        formatted_change = f"{change_rate:+.2f}%"
                        answer = f"{formatted_value} ({formatted_change})"
                        result_text = f"{trade_date} {index_code} 지수: {formatted_value} (등락률: {formatted_change})"
                    else:
                        answer = formatted_value
                        result_text = f"{trade_date} {index_code} 지수: {formatted_value}"
                else:
                    return {
                        "generated_answer": "데이터 없음",
                        "description": "지수 값이 없습니다.",
                        "result": "지수 값을 조회할 수 없습니다.",
                    }

                return {
                    "generated_answer": answer,
                    "result": result_text,
                    "index_data": result,
                    "llm_plan": {
                        "task_type": "INDEX_INQUIRY",
                        "index_code": index_code,
                        "trade_date": trade_date,
                    }
                }

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }


class Task8Executor(TaskExecutor):
    """Task 8: Market Average Comparison

    Compares a stock's change rate against the market average.
    시장 평균 = 동일 market(KOSPI/KOSDAQ)의 전체 종목 등락률 평균

    Example query: "2025-06-18에 셀트리온의 등락률이 시장 평균보다 높은가?"
    Expected answer: "아니오 (+0.31% < 시장평균 +0.65%)"

    [1선 방어] canonical_params 사용:
    - original_query에서 trade_date, stock_name 추출
    - 직접 서비스 호출로 안전한 쿼리 실행
    """

    def execute(self, state: AgentState) -> Dict[str, Any]:
        from services.market_avg_compare_service import (
            get_market_avg_compare_service,
        )

        query = state.get("query", "")
        parsed = self.parser.parse_query(query)

        if parsed.get("date_error"):
            return {
                "generated_answer": "입력 검증 실패",
                "result": parsed["date_error"],
                "input_error": "invalid_date",
            }

        # [1선 방어] canonical params 추출
        canonical_params = self._get_canonical_params(query)

        # Trace parsed data
        trace = get_current_trace()
        if trace:
            trace.set_parsed(
                stock_candidates=[parsed.get("stock_name")] if parsed.get("stock_name") else [],
                dates=[parsed.get("date")] if parsed.get("date") else [],
                raw_parsed=parsed,
                canonical_params=canonical_params
            )

        # [1선 방어] canonical_params 우선 사용 (fallback: parsed)
        stock_name = canonical_params.get("stock_name") or parsed.get("stock_name")
        target_date = canonical_params.get("trade_date") or parsed.get("date")

        # Validation
        if not stock_name:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "종목명을 찾을 수 없습니다.",
                "result": "종목을 찾을 수 없습니다.",
            }

        if not target_date:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": "날짜를 찾을 수 없습니다.",
                "result": "시장 평균 비교 기준 날짜를 명시해주세요.",
            }

        try:
            # Use service layer for business logic
            service = get_market_avg_compare_service()
            compare_result = service.compare(stock_name, target_date)

            # Trace SQL execution with enhanced debug info
            trace_sql(
                method_name="compare_stock_vs_market_avg",
                parameters={
                    "stock_name": stock_name,
                    "target_date": target_date,
                    "stock_code": compare_result.stock_code,
                    "market": compare_result.market,
                },
                row_count=1 if compare_result.success else 0,
                table_or_view="v_stock_daily"
            )

            if not compare_result.success:
                if compare_result.error_type == "NO_DATA":
                    return build_no_data_state(
                        subject=stock_name,
                        requested_date=target_date,
                        latest_available_date=compare_result.latest_available_date,
                        extra={
                            "market_comparison_debug": compare_result.to_dict(),
                            "llm_plan": {
                                "task_type": "MARKET_AVERAGE_COMPARISON",
                                "stock_name": stock_name,
                                "target_date": target_date,
                            },
                        },
                    )
                return {
                    "generated_answer": "SQL 조회 실패",
                    "description": compare_result.error,
                    "result": compare_result.error,
                    # Debug info for trace
                    "market_comparison_debug": compare_result.to_dict(),
                }

            # Format output using service
            formatted = service.format_result(compare_result)

            # Build response with trace info
            response = {
                "generated_answer": formatted["answer"],
                "result": formatted["result"],
                "market_comparison": compare_result.to_dict(),
                "llm_plan": {
                    "task_type": "MARKET_AVG_COMPARE",
                    "stock_name": stock_name,
                    "target_date": target_date,
                },
            }

            # Add debug/trace info if trace enabled
            if trace:
                trace_filter(
                    step_name="market_avg_compare",
                    before_count=compare_result.n_stocks_used,
                    after_count=1,
                    filter_reason=(
                        f"stock_code={compare_result.stock_code}, "
                        f"market={compare_result.market}, "
                        f"stock_change_rate={compare_result.stock_change_rate}, "
                        f"market_avg_change_rate={compare_result.market_avg_change_rate}, "
                        f"n_stocks_used={compare_result.n_stocks_used}"
                    )
                )

            return response

        except Exception as e:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(e),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }


class Task9Executor(TaskExecutor):
    """Task 9: filter stocks by KRX market-cap grade."""

    def execute(self, state: AgentState) -> Dict[str, Any]:
        query = state.get("query", "")
        grade = self.parser.parse_market_cap_grade(query)
        market = self.parser.parse_market(query)
        limit = self.parser.parse_limit(query, default=5)

        if not grade:
            return {
                "generated_answer": "등급 기준 필요",
                "result": "대형주, 중형주, 소형주 중 하나를 명시해주세요.",
            }

        try:
            with get_db_session() as session:
                repo = StockPeerGroupsRepository(session)
                results = repo.list_by_market_cap_grade(
                    grade=grade,
                    market=market,
                    limit=limit,
                )
                results = filter_special_stocks(results, exclude_special=True)
                trace_sql(
                    method_name="list_by_market_cap_grade",
                    parameters={"grade": grade, "market": market, "limit": limit},
                    row_count=len(results),
                    table_or_view="stock_peer_groups",
                )
                if not results:
                    scope = f"{market} " if market else ""
                    return {
                        "generated_answer": "조건에 맞는 종목 없음",
                        "result": f"{scope}{grade} 조건에 맞는 종목이 없습니다.",
                    }
                names = [str(item.get("stock_name", "")) for item in results if item.get("stock_name")]
                scope = f"{market} " if market else ""
                return {
                    "generated_answer": ", ".join(names),
                    "result": f"{scope}{grade} 상위 {len(names)}개 종목: {', '.join(names)}",
                    "search_results": results,
                    "llm_plan": {
                        "task_type": "MARKET_CAP_GRADE_FILTER",
                        "market": market,
                        "grade": grade,
                        "limit": limit,
                    },
                }
        except Exception as exc:
            return {
                "generated_answer": "SQL 조회 실패",
                "description": str(exc),
                "result": "데이터베이스 조회 중 오류가 발생했습니다.",
            }


# Task executor factory
def get_task_executor(task_route: str) -> TaskExecutor:
    """Get appropriate task executor based on route"""
    executors = {
        "route_to_task_1": Task1Executor,
        "route_to_task_2": Task2Executor,
        "route_to_task_3": Task3Executor,
        "route_to_task_4": Task4Executor,
        "route_to_task_5": Task5Executor,
        "route_to_task_6": Task6Executor,
        "route_to_task_7": Task7Executor,
        "route_to_task_8": Task8Executor,
        "route_to_task_9": Task9Executor,
    }

    executor_class = executors.get(task_route, Task4Executor)
    return executor_class()

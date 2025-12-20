"""
Safe Search Module - 안전한 검색 및 결과 병합

queryfInit.md 섹션 3 구현:
- original_query로 검색 (필수)
- agent_query로 검색 (조건부)
- 결과 병합 및 랭킹

Updated: 2024-12 - Added SPAC/ETF/Fund exclusion filter (Category C(P5))
Updated: 2024-12 - P0/P0.5 안정성 개선
- P0: DriftDetector 생성/호출 실패 시에도 서비스 계속
- P0.5: drift_check_status 명시적 기록 (스킵 사유 추적)

Updated: 2024-12 - 3선 방어: Fallback 강화
- 1선(Parameter Injection) 실패 시 안전 메서드로 fallback
- SQL 실행 오류 시 rule-based 쿼리로 재시도
- fallback 사유 명시적 기록
"""
from typing import List, Dict, Any, Optional, Tuple, Literal
from dataclasses import dataclass, field
from database.connection import get_db_session
from database.repository import StockDailyViewRepository
from services.stock_filter import StockTypeFilter, get_stock_filter


# P0.5: drift_check_status 타입 정의
DriftCheckStatus = Literal["ok", "skipped_no_rewrite", "disabled", "error"]

# 3선 방어: fallback 사유 타입 정의
FallbackReason = Literal[
    "none",                      # fallback 없음
    "param_injection_violation", # 1선 방어 실패
    "sql_error",                 # SQL 실행 오류
    "llm_generation_failed",     # LLM SQL 생성 실패
    "parser_missing",            # 파서 결과 누락
    "validation_failed",         # 검증 실패
]


@dataclass
class SearchResult:
    """검색 결과 단일 항목"""
    stock_name: str
    stock_code: int
    data: Dict[str, Any]
    score: float = 0.0
    source: str = "original"  # "original" | "agent"


@dataclass
class MergedSearchResult:
    """병합된 검색 결과"""
    results: List[SearchResult] = field(default_factory=list)
    user_docs_count: int = 0
    agent_docs_count: int = 0
    merged_docs_count: int = 0
    used_agent_query: bool = False
    drift_detected: bool = False
    drift_reasons: List[str] = field(default_factory=list)
    # Filter stats (Category C(P5))
    excluded_count: int = 0
    excluded_special: bool = True  # 비일반 종목 제외 여부
    # P0.5: 드리프트 검사 상태 추적
    drift_check_status: DriftCheckStatus = "ok"
    drift_error: Optional[str] = None  # 에러 시 예외 요약
    # P2: 판단 근거 명확화
    token_drift: bool = False
    similarity_score: Optional[float] = None
    similarity_triggered: bool = False
    drift_reason: str = "no_drift"
    # 3선 방어: Fallback 상태 추적
    safe_search_used: bool = False
    safe_search_reason: FallbackReason = "none"
    sql_used: str = "direct"  # "direct" | "llm_sql" | "fallback_sql"
    param_injection: str = "not_applicable"  # "enforced" | "violation" | "not_applicable"


class SafeSearch:
    """
    안전한 검색 래퍼 (queryfInit.md 전략 1)

    원칙:
    1. original_query 검색은 항상 실행 (필수)
    2. agent_query 검색은 드리프트 미감지 시에만 실행
    3. 두 결과를 점수 기반으로 병합

    P0 안전성:
    - DriftDetector 생성 실패 시 drift 검사 비활성화
    - DriftDetector 호출 실패 시 원본 쿼리만 사용
    """

    # 가중치 설정 (queryfInit.md 섹션 7.2)
    W_USER = 0.7   # 사용자 쿼리 가중치
    W_AGENT = 0.3  # 에이전트 쿼리 가중치

    def __init__(
        self,
        drift_detector=None,
        stock_filter: Optional[StockTypeFilter] = None,
        exclude_special_stocks: bool = True
    ):
        """
        Args:
            drift_detector: 드리프트 감지기 (없으면 새로 생성, 실패 시 None)
            stock_filter: 종목 필터 (없으면 기본 필터 사용)
            exclude_special_stocks: 비일반 종목 제외 여부 (기본: True)
        """
        # P0: DriftDetector 생성을 try/except로 감싸기
        self._drift_detector = None
        self._drift_detector_error: Optional[str] = None

        if drift_detector is not None:
            self._drift_detector = drift_detector
        else:
            try:
                from .drift_detector import DriftDetector
                self._drift_detector = DriftDetector()
            except Exception as e:
                # P0: 생성 실패해도 서비스 계속
                self._drift_detector_error = str(e)
                self._drift_detector = None

        self.stock_filter = stock_filter or get_stock_filter()
        self.exclude_special_stocks = exclude_special_stocks

    @property
    def drift_detector(self):
        """P0: drift_detector 안전 접근"""
        return self._drift_detector

    def search_stocks_by_condition(
        self,
        query: str,
        target_date: str,
        conditions: Dict[str, Any],
        exclude_special: Optional[bool] = None
    ) -> Tuple[List[SearchResult], int]:
        """
        조건 기반 종목 검색

        Args:
            query: 검색 쿼리 (점수 계산용)
            target_date: 검색 날짜
            conditions: 검색 조건 딕셔너리
            exclude_special: 비일반 종목 제외 여부 (None이면 기본값 사용)

        Returns:
            (검색 결과 리스트, 제외된 종목 수)
        """
        results = []
        excluded_count = 0

        # 필터 ON/OFF 결정
        should_exclude = exclude_special if exclude_special is not None else self.exclude_special_stocks

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)

                # 조건별 검색 분기
                if "price_change" in conditions:
                    data = repo.get_stocks_by_price_change(
                        target_date=target_date,
                        change_rate=conditions["price_change"]["value"],
                        operator=conditions["price_change"].get("operator", ">="),
                        market=conditions.get("market")
                    )
                elif "volume" in conditions:
                    data = repo.get_stocks_by_volume(
                        target_date=target_date,
                        min_volume=conditions["volume"],
                        market=conditions.get("market")
                    )
                elif "volume_change" in conditions:
                    data = repo.get_stocks_by_volume_change(
                        target_date=target_date,
                        change_rate=conditions["volume_change"],
                        market=conditions.get("market")
                    )
                elif "price_range" in conditions:
                    data = repo.get_stocks_by_close_price_range(
                        target_date=target_date,
                        min_price=conditions["price_range"].get("min", 0),
                        max_price=conditions["price_range"].get("max", float('inf')),
                        market=conditions.get("market")
                    )
                elif "signal_type" in conditions:
                    signal = conditions["signal_type"]
                    if signal == "GOLDEN_CROSS":
                        data = repo.get_golden_cross_stocks(target_date=target_date)
                    elif signal == "DEAD_CROSS":
                        data = repo.get_dead_cross_stocks(target_date=target_date)
                    elif signal in ["RSI_OVERBOUGHT", "RSI_OVERSOLD"]:
                        threshold = 70 if signal == "RSI_OVERBOUGHT" else 30
                        data = repo.get_stocks_by_rsi(
                            target_date=target_date,
                            rsi_threshold=threshold,
                            signal_type=signal
                        )
                    else:
                        data = []
                else:
                    data = []

                # 비일반 종목 필터링 (Category C(P5))
                if should_exclude and data:
                    filter_result = self.stock_filter.filter_stocks(data, exclude_special=True)
                    data = filter_result.filtered
                    excluded_count = filter_result.excluded_count

                # SearchResult로 변환
                for item in data:
                    results.append(SearchResult(
                        stock_name=item.get("stock_name", ""),
                        stock_code=item.get("stock_code", 0),
                        data=item,
                        score=1.0,  # 기본 점수
                        source="original"
                    ))

        except Exception as e:
            print(f"[SafeSearch] 검색 오류: {e}")

        return results, excluded_count

    def calculate_relevance_score(
        self,
        result: SearchResult,
        query: str,
        is_agent: bool = False
    ) -> float:
        """
        관련도 점수 계산 (queryfInit.md 섹션 3-1)

        기준:
        - 원본 쿼리와의 관련도
        - 종목명 일치 여부
        - 데이터 품질 (값 존재 여부)
        """
        score = 0.0

        # 종목명이 쿼리에 포함되면 가산점
        if result.stock_name and result.stock_name in query:
            score += 0.3

        # 데이터 완전성 점수
        data_fields = ["close_price", "volume", "change_rate", "rsi"]
        for fld in data_fields:
            if result.data.get(fld) is not None:
                score += 0.1

        # 에이전트 쿼리 결과는 가중치 적용
        weight = self.W_AGENT if is_agent else self.W_USER
        score = score * weight + (1.0 * weight)  # 기본 점수 포함

        return min(score, 1.0)  # 최대 1.0

    def merge_and_rank(
        self,
        user_results: List[SearchResult],
        agent_results: List[SearchResult],
        original_query: str
    ) -> List[SearchResult]:
        """
        검색 결과 병합 및 랭킹 (queryfInit.md 전략)

        병합 기준:
        - 동일 종목은 점수 합산
        - 중복 제거
        - 점수 기준 정렬
        """
        merged: Dict[int, SearchResult] = {}

        # 사용자 쿼리 결과 추가
        for result in user_results:
            result.score = self.calculate_relevance_score(
                result, original_query, is_agent=False
            )
            key = result.stock_code
            if key not in merged:
                merged[key] = result
            else:
                # 점수 합산
                merged[key].score += result.score

        # 에이전트 쿼리 결과 추가
        for result in agent_results:
            result.score = self.calculate_relevance_score(
                result, original_query, is_agent=True
            )
            key = result.stock_code

            if key not in merged:
                result.source = "agent"
                merged[key] = result
            else:
                # 점수 합산 (기존 결과에 에이전트 점수 추가)
                merged[key].score += result.score
                merged[key].source = "both"

        # 점수 기준 정렬
        sorted_results = sorted(
            merged.values(),
            key=lambda x: x.score,
            reverse=True
        )

        return sorted_results

    def safe_search(
        self,
        original_query: str,
        agent_query: Optional[str],
        target_date: str,
        conditions: Dict[str, Any],
        exclude_special: Optional[bool] = None,
        parsed_dates: Optional[List[str]] = None,
    ) -> MergedSearchResult:
        """
        안전한 검색 메인 함수 (queryfInit.md 섹션 3)

        Flow:
        1. original_query로 검색 (항상)
        2. 드리프트 검사
        3. 드리프트 없으면 agent_query로 추가 검색
        4. 결과 병합

        Args:
            original_query: 사용자 원본 쿼리
            agent_query: 에이전트가 생성한 쿼리
            target_date: 검색 날짜
            conditions: 검색 조건
            exclude_special: 비일반 종목 제외 여부 (None이면 기본값 사용)
            parsed_dates: query_parser가 파싱한 날짜 리스트 (P1)

        Returns:
            MergedSearchResult: 병합된 검색 결과
        """
        result = MergedSearchResult()

        # 필터 ON/OFF 결정
        should_exclude = exclude_special if exclude_special is not None else self.exclude_special_stocks
        result.excluded_special = should_exclude

        # 1. 원본 쿼리로 검색 (필수)
        user_results, user_excluded = self.search_stocks_by_condition(
            query=original_query,
            target_date=target_date,
            conditions=conditions,
            exclude_special=should_exclude
        )
        result.user_docs_count = len(user_results)
        result.excluded_count = user_excluded

        # 2. agent_query 검증
        agent_results = []

        # P0.5: drift_check_status 명시적 기록
        if not agent_query or agent_query.strip() == original_query.strip():
            # agent_query가 없거나 원본과 동일 → 스킵
            result.drift_check_status = "skipped_no_rewrite"
            result.drift_detected = False
            result.drift_reasons = []
        elif self._drift_detector is None:
            # P0: DriftDetector가 없으면 비활성
            result.drift_check_status = "disabled"
            result.drift_error = self._drift_detector_error
            result.drift_detected = False
            result.drift_reasons = []
        else:
            # 드리프트 검사 시도
            try:
                drift_result = self._drift_detector.detect_drift(
                    original_query, agent_query, parsed_dates
                )

                result.drift_check_status = "ok"
                result.drift_detected = drift_result.is_drift
                result.drift_reasons = drift_result.reasons
                result.token_drift = drift_result.token_drift
                result.similarity_score = drift_result.similarity_score
                result.similarity_triggered = drift_result.similarity_triggered
                result.drift_reason = drift_result.drift_reason

                # 3. 드리프트 없으면 agent_query로 추가 검색
                if not drift_result.is_drift:
                    agent_results, agent_excluded = self.search_stocks_by_condition(
                        query=agent_query,
                        target_date=target_date,
                        conditions=conditions,
                        exclude_special=should_exclude
                    )
                    result.agent_docs_count = len(agent_results)
                    result.excluded_count += agent_excluded
                    result.used_agent_query = True

            except Exception as e:
                # P0: 드리프트 검사 실패해도 서비스 계속
                result.drift_check_status = "error"
                result.drift_error = str(e)
                result.drift_detected = False
                result.drift_reasons = []

        # 4. 결과 병합
        if agent_results:
            merged = self.merge_and_rank(user_results, agent_results, original_query)
        else:
            # 에이전트 결과 없으면 사용자 결과만
            for r in user_results:
                r.score = self.calculate_relevance_score(r, original_query, False)
            merged = sorted(user_results, key=lambda x: x.score, reverse=True)

        result.results = merged
        result.merged_docs_count = len(merged)

        return result


    # ═══════════════════════════════════════════════════════════════════════════
    # 3선 방어: Fallback Methods (Task별 안전 쿼리)
    # ═══════════════════════════════════════════════════════════════════════════

    def fallback_task1(
        self,
        stock_name: str,
        trade_date: str,
        exclude_special: Optional[bool] = None
    ) -> Tuple[List[SearchResult], str]:
        """
        Task1 (단일종목 조회) Fallback

        Args:
            stock_name: 종목명
            trade_date: 거래일

        Returns:
            (결과 리스트, fallback 사유)
        """
        results = []
        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                data = repo.get_stock_by_date(stock_name, trade_date)
                if data:
                    results.append(SearchResult(
                        stock_name=data.get("stock_name", stock_name),
                        stock_code=data.get("stock_code", 0),
                        data=data,
                        score=1.0,
                        source="fallback"
                    ))
        except Exception as e:
            return [], f"fallback_error: {e}"

        return results, "fallback_task1"

    def fallback_task2_price_change(
        self,
        trade_date: str,
        change_rate: float,
        operator: str = ">=",
        market: Optional[str] = None,
        exclude_special: Optional[bool] = None
    ) -> Tuple[List[SearchResult], str]:
        """
        Task2 (등락률 조건검색) Fallback
        """
        results = []
        should_exclude = exclude_special if exclude_special is not None else self.exclude_special_stocks

        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                data = repo.get_stocks_by_price_change(
                    target_date=trade_date,
                    change_rate=change_rate,
                    operator=operator,
                    market=market
                )

                if should_exclude and data:
                    filter_result = self.stock_filter.filter_stocks(data, exclude_special=True)
                    data = filter_result.filtered

                for item in data:
                    results.append(SearchResult(
                        stock_name=item.get("stock_name", ""),
                        stock_code=item.get("stock_code", 0),
                        data=item,
                        score=1.0,
                        source="fallback"
                    ))
        except Exception as e:
            return [], f"fallback_error: {e}"

        return results, "fallback_task2_price_change"

    def fallback_task6_compare(
        self,
        stock_name_1: str,
        stock_name_2: str,
        trade_date: str,
        metric: str = "close_price"
    ) -> Tuple[Dict[str, Any], str]:
        """
        Task6 (종목비교) Fallback

        두 종목을 각각 안전하게 조회 후 비교
        """
        try:
            with get_db_session() as session:
                repo = StockDailyViewRepository(session)
                result = repo.compare_stocks(
                    stock_name_1=stock_name_1,
                    stock_name_2=stock_name_2,
                    target_date=trade_date,
                    metric=metric
                )
                return result, "fallback_task6"
        except Exception as e:
            return {}, f"fallback_error: {e}"

    def fallback_task8_market_avg(
        self,
        stock_name: str,
        trade_date: str
    ) -> Tuple[Dict[str, Any], str]:
        """
        Task8 (시장평균비교) Fallback
        """
        try:
            from services.market_avg_compare_service import get_market_avg_compare_service
            service = get_market_avg_compare_service()
            result = service.compare(stock_name, trade_date)
            return result, "fallback_task8"
        except Exception as e:
            return {}, f"fallback_error: {e}"

    def execute_with_fallback(
        self,
        task_type: str,
        canonical_params: Dict[str, Any],
        llm_sql: Optional[str] = None,
        validation_result: Optional[Dict[str, Any]] = None,
        exclude_special: Optional[bool] = None
    ) -> MergedSearchResult:
        """
        3선 방어: Fallback 통합 실행

        Flow:
        1. validation_result 확인 → 실패면 바로 fallback
        2. llm_sql 있으면 실행 시도
        3. 실패 시 task_type별 fallback 호출

        Args:
            task_type: "task1", "task2", "task6", "task8"
            canonical_params: parse_canonical_params 결과
            llm_sql: LLM이 생성한 SQL (있으면)
            validation_result: validate_llm_sql 결과

        Returns:
            MergedSearchResult with fallback status
        """
        result = MergedSearchResult()
        result.excluded_special = exclude_special if exclude_special is not None else self.exclude_special_stocks

        # 1. Validation 실패 체크
        if validation_result and not validation_result.get("ok", False):
            result.safe_search_used = True
            result.safe_search_reason = "param_injection_violation"
            result.sql_used = "fallback_sql"
            result.param_injection = "violation"
            return self._execute_fallback(task_type, canonical_params, result)

        # 2. LLM SQL 실행 시도
        if llm_sql:
            try:
                from services.sql_guard import run_sql_with_forced_params
                rows = run_sql_with_forced_params(llm_sql, canonical_params)

                for row in rows:
                    result.results.append(SearchResult(
                        stock_name=row.get("stock_name", ""),
                        stock_code=row.get("stock_code", 0),
                        data=row,
                        score=1.0,
                        source="llm_sql"
                    ))
                result.sql_used = "llm_sql"
                result.param_injection = "enforced"
                result.merged_docs_count = len(result.results)
                return result

            except Exception as e:
                # SQL 실행 오류 → fallback
                result.safe_search_used = True
                result.safe_search_reason = "sql_error"
                result.sql_used = "fallback_sql"
                result.drift_error = str(e)
                return self._execute_fallback(task_type, canonical_params, result)

        # 3. LLM SQL 없음 → 바로 fallback
        result.safe_search_used = True
        result.safe_search_reason = "llm_generation_failed"
        result.sql_used = "fallback_sql"
        return self._execute_fallback(task_type, canonical_params, result)

    def _execute_fallback(
        self,
        task_type: str,
        canonical_params: Dict[str, Any],
        result: MergedSearchResult
    ) -> MergedSearchResult:
        """Task별 fallback 실행"""

        trade_date = canonical_params.get("trade_date")
        stock_name = canonical_params.get("stock_name")
        stock_names = canonical_params.get("stock_names", [])
        market = canonical_params.get("market")

        if task_type == "task1" and stock_name and trade_date:
            results, _ = self.fallback_task1(stock_name, trade_date)
            result.results = results

        elif task_type == "task2" and trade_date:
            # 기본 fallback: 등락률 5% 이상
            results, _ = self.fallback_task2_price_change(
                trade_date=trade_date,
                change_rate=5.0,
                operator=">=",
                market=market
            )
            result.results = results

        elif task_type == "task6" and len(stock_names) >= 2 and trade_date:
            compare_result, _ = self.fallback_task6_compare(
                stock_name_1=stock_names[0],
                stock_name_2=stock_names[1],
                trade_date=trade_date
            )
            # 비교 결과를 SearchResult로 변환
            if compare_result:
                result.results.append(SearchResult(
                    stock_name=compare_result.get("winner", ""),
                    stock_code=0,
                    data=compare_result,
                    score=1.0,
                    source="fallback"
                ))

        elif task_type == "task8" and stock_name and trade_date:
            compare_result, _ = self.fallback_task8_market_avg(stock_name, trade_date)
            if compare_result:
                result.results.append(SearchResult(
                    stock_name=stock_name,
                    stock_code=0,
                    data=compare_result,
                    score=1.0,
                    source="fallback"
                ))

        result.merged_docs_count = len(result.results)
        return result


def create_safe_searcher(exclude_special_stocks: bool = True) -> SafeSearch:
    """
    SafeSearch 인스턴스 팩토리

    Args:
        exclude_special_stocks: 비일반 종목 제외 여부 (기본: True)

    Note:
        P0: DriftDetector 생성 실패 시에도 SafeSearch는 정상 반환
        (drift_detector=None으로 동작)
    """
    return SafeSearch(
        drift_detector=None,  # SafeSearch 내부에서 안전하게 생성
        exclude_special_stocks=exclude_special_stocks
    )

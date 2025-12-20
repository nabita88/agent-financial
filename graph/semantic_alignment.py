"""
Semantic Alignment Checker Module

TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 기반 의미적 정합성 검사 구현:
- 질문 의도와 SQL 의도 일치 여부 검증
- 규칙 기반 의도 추출 (LLM 호출 없이 빠른 검증)
- 금융 도메인 특화 키워드 매핑

Usage:
    from graph.semantic_alignment import get_semantic_checker

    checker = get_semantic_checker()
    result = checker.check_alignment(
        question="삼성전자 2024-12-20 종가",
        sql="SELECT close_price FROM v_stock_daily WHERE stock_name = :stock_name"
    )

    if result.is_aligned:
        print("의미적 정합성 OK")
    else:
        print(f"불일치: {result.issues}")
"""
import os
import re
import logging
from typing import Dict, Any, List, Optional, Set, Tuple
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Configuration (graph/config.py 연동)
# ═══════════════════════════════════════════════════════════════════════════════

# Fallback: config.py 로드 실패 시 환경변수 직접 사용
SEMANTIC_ALIGNMENT_ENABLED = os.getenv("SEMANTIC_ALIGNMENT_ENABLED", "1") == "1"
SEMANTIC_ALIGNMENT_THRESHOLD = float(os.getenv("SEMANTIC_ALIGNMENT_THRESHOLD", "0.5"))

def _get_config_values():
    """중앙 config에서 설정값 가져오기"""
    try:
        from graph.config import get_config
        config = get_config()
        return config.semantic_alignment_enabled, config.semantic_alignment_threshold
    except ImportError:
        return SEMANTIC_ALIGNMENT_ENABLED, SEMANTIC_ALIGNMENT_THRESHOLD


# ═══════════════════════════════════════════════════════════════════════════════
# Intent Types
# ═══════════════════════════════════════════════════════════════════════════════

class QueryIntent(str, Enum):
    """질문 의도 유형"""
    PRICE_LOOKUP = "price_lookup"           # 가격 조회 (종가, 시가, 고가, 저가)
    VOLUME_LOOKUP = "volume_lookup"         # 거래량 조회
    CHANGE_RATE = "change_rate"             # 등락률 조회
    CONDITION_SEARCH = "condition_search"   # 조건 검색 (N% 이상 등)
    RANKING = "ranking"                     # 순위/상위 조회
    COMPARISON = "comparison"               # 종목 비교
    TECHNICAL = "technical"                 # 기술적 지표 (RSI, 골든크로스)
    INDEX = "index"                         # 지수 조회
    AGGREGATION = "aggregation"             # 집계 (평균, 합계, 개수)
    TIME_SERIES = "time_series"             # 기간 분석
    UNKNOWN = "unknown"


class SQLOperation(str, Enum):
    """SQL 연산 유형"""
    SELECT_SINGLE = "select_single"         # 단일 값 조회
    SELECT_MULTIPLE = "select_multiple"     # 다중 값 조회
    AGGREGATE = "aggregate"                 # 집계 (COUNT, SUM, AVG, etc.)
    RANKING = "ranking"                     # 순위 (ORDER BY + LIMIT)
    COMPARISON = "comparison"               # 비교 (IN, BETWEEN)
    FILTER = "filter"                       # 필터링 (WHERE)
    JOIN = "join"                           # 테이블 조인
    GROUP = "group"                         # 그룹화 (GROUP BY)


# ═══════════════════════════════════════════════════════════════════════════════
# Intent Extraction Patterns
# ═══════════════════════════════════════════════════════════════════════════════

# 질문 의도 키워드 매핑
QUESTION_INTENT_KEYWORDS: Dict[QueryIntent, List[str]] = {
    QueryIntent.PRICE_LOOKUP: [
        "종가", "시가", "고가", "저가", "가격", "주가", "현재가", "마감가",
        "얼마", "몇 원", "몇원",
    ],
    QueryIntent.VOLUME_LOOKUP: [
        "거래량", "체결량", "거래대금", "매매량",
    ],
    QueryIntent.CHANGE_RATE: [
        "등락률", "수익률", "상승률", "하락률", "변동률", "퍼센트", "%",
        "올랐", "떨어졌", "상승", "하락",
    ],
    QueryIntent.CONDITION_SEARCH: [
        "이상", "이하", "초과", "미만", "넘는", "넘은",
        "조건", "찾아", "검색", "종목",
    ],
    QueryIntent.RANKING: [
        "상위", "하위", "순위", "1위", "탑", "top", "best", "worst",
        "가장", "제일", "높은", "낮은", "많은", "적은",
    ],
    QueryIntent.COMPARISON: [
        "비교", "vs", "대비", "차이", "어느", "누가", "뭐가",
        "더 높", "더 낮", "더 많",
    ],
    QueryIntent.TECHNICAL: [
        "rsi", "RSI", "골든크로스", "데드크로스", "이동평균", "정배열", "역배열",
        "5일선", "20일선", "ma", "MA", "기술적",
    ],
    QueryIntent.INDEX: [
        "지수", "코스피지수", "코스닥지수", "kospi", "kosdaq",
        "시장지수", "종합지수",
    ],
    QueryIntent.AGGREGATION: [
        "평균", "합계", "총", "전체", "몇 개", "몇개", "개수", "카운트",
    ],
    QueryIntent.TIME_SERIES: [
        "기간", "동안", "부터", "까지", "추이", "변화", "흐름",
        "일주일", "한달", "1개월", "3개월",
    ],
}

# SQL 컬럼 → 의도 매핑
COLUMN_TO_INTENT: Dict[str, QueryIntent] = {
    "close_price": QueryIntent.PRICE_LOOKUP,
    "open_price": QueryIntent.PRICE_LOOKUP,
    "high_price": QueryIntent.PRICE_LOOKUP,
    "low_price": QueryIntent.PRICE_LOOKUP,
    "adj_close": QueryIntent.PRICE_LOOKUP,
    "volume": QueryIntent.VOLUME_LOOKUP,
    "change_rate": QueryIntent.CHANGE_RATE,
    "volume_change_rate": QueryIntent.VOLUME_LOOKUP,
    "rsi": QueryIntent.TECHNICAL,
    "ma5": QueryIntent.TECHNICAL,
    "ma20": QueryIntent.TECHNICAL,
    "golden_cross": QueryIntent.TECHNICAL,
    "dead_cross": QueryIntent.TECHNICAL,
    "close_value": QueryIntent.INDEX,
}

# SQL 집계 함수 → 의도 매핑
AGGREGATE_FUNCTIONS = {"COUNT", "SUM", "AVG", "MAX", "MIN", "AVERAGE"}


# ═══════════════════════════════════════════════════════════════════════════════
# Data Structures
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class QuestionIntentResult:
    """질문 의도 분석 결과"""
    primary_intent: QueryIntent
    secondary_intents: Set[QueryIntent] = field(default_factory=set)
    keywords_found: List[str] = field(default_factory=list)
    confidence: float = 1.0


@dataclass
class SQLIntentResult:
    """SQL 의도 분석 결과"""
    primary_intent: QueryIntent
    operations: Set[SQLOperation] = field(default_factory=set)
    columns_selected: Set[str] = field(default_factory=set)
    has_aggregation: bool = False
    has_ranking: bool = False
    has_filter: bool = False
    has_comparison: bool = False


@dataclass
class AlignmentResult:
    """의미적 정합성 검사 결과"""
    is_aligned: bool = True
    alignment_score: float = 1.0
    question_intent: Optional[QuestionIntentResult] = None
    sql_intent: Optional[SQLIntentResult] = None
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_aligned": self.is_aligned,
            "alignment_score": round(self.alignment_score, 2),
            "question_intent": self.question_intent.primary_intent.value if self.question_intent else None,
            "sql_intent": self.sql_intent.primary_intent.value if self.sql_intent else None,
            "issues": self.issues,
            "warnings": self.warnings,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# SemanticAlignmentChecker Class
# ═══════════════════════════════════════════════════════════════════════════════

class SemanticAlignmentChecker:
    """
    의미적 정합성 검사기

    TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
    1. 질문 의도 추출 (키워드 기반)
    2. SQL 의도 추출 (SELECT 절, WHERE 절 분석)
    3. 의도 일치 검증
    4. 불일치 시 경고/오류 생성

    설정:
        SEMANTIC_ALIGNMENT_ENABLED: 활성화 (기본 True)
        SEMANTIC_ALIGNMENT_THRESHOLD: 정합성 임계치 (기본 0.5)
    """

    def __init__(
        self,
        enabled: Optional[bool] = None,
        threshold: Optional[float] = None,
    ):
        # 중앙 config 우선, 없으면 환경변수
        config_enabled, config_threshold = _get_config_values()
        self.enabled = enabled if enabled is not None else config_enabled
        self.threshold = threshold if threshold is not None else config_threshold
        self.intent_keywords = QUESTION_INTENT_KEYWORDS
        self.column_intent = COLUMN_TO_INTENT

    def is_enabled(self) -> bool:
        """의미적 정합성 검사 활성화 여부"""
        return self.enabled

    # ═══════════════════════════════════════════════════════════════════════════
    # Question Intent Extraction
    # ═══════════════════════════════════════════════════════════════════════════

    def extract_question_intent(self, question: str) -> QuestionIntentResult:
        """
        질문에서 의도 추출

        Args:
            question: 사용자 질문

        Returns:
            QuestionIntentResult with primary and secondary intents
        """
        question_lower = question.lower()
        intent_scores: Dict[QueryIntent, int] = {}
        keywords_found: List[str] = []

        # 키워드 매칭으로 의도 점수 계산
        for intent, keywords in self.intent_keywords.items():
            score = 0
            for keyword in keywords:
                if keyword.lower() in question_lower:
                    score += 1
                    keywords_found.append(keyword)
            if score > 0:
                intent_scores[intent] = score

        # 주요 의도 결정
        if not intent_scores:
            # 기본값: 가격 조회 (가장 흔한 쿼리)
            return QuestionIntentResult(
                primary_intent=QueryIntent.PRICE_LOOKUP,
                confidence=0.3,
            )

        # 가장 높은 점수 의도
        primary_intent = max(intent_scores.keys(), key=lambda k: intent_scores[k])
        max_score = intent_scores[primary_intent]

        # 보조 의도 (점수가 있는 다른 의도들)
        secondary_intents = {
            intent for intent, score in intent_scores.items()
            if intent != primary_intent and score > 0
        }

        # 신뢰도 계산 (키워드 매칭 수 기반)
        confidence = min(1.0, max_score / 3.0)

        return QuestionIntentResult(
            primary_intent=primary_intent,
            secondary_intents=secondary_intents,
            keywords_found=keywords_found,
            confidence=confidence,
        )

    # ═══════════════════════════════════════════════════════════════════════════
    # SQL Intent Extraction
    # ═══════════════════════════════════════════════════════════════════════════

    def extract_sql_intent(self, sql: str) -> SQLIntentResult:
        """
        SQL에서 의도 추출

        Args:
            sql: SQL 쿼리

        Returns:
            SQLIntentResult with operations and intents
        """
        sql_upper = sql.upper()
        operations: Set[SQLOperation] = set()
        columns: Set[str] = set()

        # 1. SELECT 절 분석
        select_match = re.search(r'SELECT\s+(.+?)\s+FROM', sql, re.IGNORECASE | re.DOTALL)
        if select_match:
            select_part = select_match.group(1)

            # 컬럼 추출
            for part in select_part.split(","):
                part = part.strip().lower()
                # 테이블 prefix 제거
                if "." in part:
                    part = part.split(".")[-1]
                # AS 별칭 제거
                if " as " in part:
                    part = part.split(" as ")[0].strip()
                # 함수 내부 컬럼
                func_match = re.search(r'\w+\((\w+)\)', part)
                if func_match:
                    columns.add(func_match.group(1))
                elif part and part != "*":
                    columns.add(part.strip())

        # 2. 집계 함수 감지
        has_aggregation = any(func in sql_upper for func in AGGREGATE_FUNCTIONS)
        if has_aggregation:
            operations.add(SQLOperation.AGGREGATE)

        # 3. ORDER BY + LIMIT 감지 (순위)
        has_ranking = "ORDER BY" in sql_upper and "LIMIT" in sql_upper
        if has_ranking:
            operations.add(SQLOperation.RANKING)

        # 4. WHERE 절 감지 (필터)
        has_filter = "WHERE" in sql_upper
        if has_filter:
            operations.add(SQLOperation.FILTER)

        # 5. 비교 연산 감지
        has_comparison = any(op in sql_upper for op in [" IN ", " BETWEEN ", " IN("])
        if has_comparison:
            operations.add(SQLOperation.COMPARISON)

        # 6. JOIN 감지
        if "JOIN" in sql_upper:
            operations.add(SQLOperation.JOIN)

        # 7. GROUP BY 감지
        if "GROUP BY" in sql_upper:
            operations.add(SQLOperation.GROUP)

        # 8. 컬럼 기반 의도 추론
        column_intents = set()
        for col in columns:
            if col in self.column_intent:
                column_intents.add(self.column_intent[col])

        # 주요 의도 결정
        primary_intent = QueryIntent.UNKNOWN
        if has_aggregation:
            primary_intent = QueryIntent.AGGREGATION
        elif has_ranking:
            primary_intent = QueryIntent.RANKING
        elif column_intents:
            # 컬럼 기반 의도 중 첫 번째
            primary_intent = next(iter(column_intents))

        # SELECT 단일 vs 다중
        if len(columns) == 1 and not has_aggregation:
            operations.add(SQLOperation.SELECT_SINGLE)
        elif len(columns) > 1:
            operations.add(SQLOperation.SELECT_MULTIPLE)

        return SQLIntentResult(
            primary_intent=primary_intent,
            operations=operations,
            columns_selected=columns,
            has_aggregation=has_aggregation,
            has_ranking=has_ranking,
            has_filter=has_filter,
            has_comparison=has_comparison,
        )

    # ═══════════════════════════════════════════════════════════════════════════
    # Alignment Check
    # ═══════════════════════════════════════════════════════════════════════════

    def check_alignment(
        self,
        question: str,
        sql: str,
    ) -> AlignmentResult:
        """
        질문과 SQL의 의미적 정합성 검사

        Args:
            question: 사용자 질문
            sql: 생성된 SQL

        Returns:
            AlignmentResult with alignment status and details
        """
        result = AlignmentResult()

        if not self.enabled:
            return result

        # 1. 질문 의도 추출
        question_intent = self.extract_question_intent(question)
        result.question_intent = question_intent

        # 2. SQL 의도 추출
        sql_intent = self.extract_sql_intent(sql)
        result.sql_intent = sql_intent

        # 3. 의도 일치 검증
        issues, warnings = self._compare_intents(question_intent, sql_intent)
        result.issues = issues
        result.warnings = warnings

        # 4. 정합성 점수 계산
        score = self._calculate_alignment_score(question_intent, sql_intent)
        result.alignment_score = score

        # 5. 최종 판정
        result.is_aligned = score >= self.threshold and len(issues) == 0

        logger.info(
            f"[SemanticAlignment] score={score:.2f}, "
            f"q_intent={question_intent.primary_intent.value}, "
            f"sql_intent={sql_intent.primary_intent.value}, "
            f"aligned={result.is_aligned}"
        )

        return result

    def _compare_intents(
        self,
        q_intent: QuestionIntentResult,
        sql_intent: SQLIntentResult,
    ) -> Tuple[List[str], List[str]]:
        """의도 비교 및 이슈 생성"""
        issues = []
        warnings = []

        # 1. 주요 의도 불일치 검사
        q_primary = q_intent.primary_intent
        sql_primary = sql_intent.primary_intent

        # 호환 가능한 의도 쌍 정의
        compatible_pairs = {
            (QueryIntent.PRICE_LOOKUP, QueryIntent.PRICE_LOOKUP),
            (QueryIntent.PRICE_LOOKUP, QueryIntent.UNKNOWN),
            (QueryIntent.VOLUME_LOOKUP, QueryIntent.VOLUME_LOOKUP),
            (QueryIntent.CHANGE_RATE, QueryIntent.CHANGE_RATE),
            (QueryIntent.TECHNICAL, QueryIntent.TECHNICAL),
            (QueryIntent.INDEX, QueryIntent.INDEX),
            (QueryIntent.CONDITION_SEARCH, QueryIntent.PRICE_LOOKUP),
            (QueryIntent.CONDITION_SEARCH, QueryIntent.CHANGE_RATE),
            (QueryIntent.CONDITION_SEARCH, QueryIntent.VOLUME_LOOKUP),
            (QueryIntent.RANKING, QueryIntent.RANKING),
            (QueryIntent.RANKING, QueryIntent.AGGREGATION),
            (QueryIntent.COMPARISON, QueryIntent.COMPARISON),
            (QueryIntent.AGGREGATION, QueryIntent.AGGREGATION),
            (QueryIntent.TIME_SERIES, QueryIntent.AGGREGATION),
        }

        # 의도 호환성 검사
        if q_primary != QueryIntent.UNKNOWN and sql_primary != QueryIntent.UNKNOWN:
            if (q_primary, sql_primary) not in compatible_pairs:
                # 보조 의도에서 일치하는지 확인
                if sql_primary not in q_intent.secondary_intents:
                    warnings.append(
                        f"의도 불일치 가능: 질문={q_primary.value}, SQL={sql_primary.value}"
                    )

        # 2. 특정 패턴 검사

        # 순위 질문인데 ORDER BY/LIMIT 없음
        if q_primary == QueryIntent.RANKING:
            if not sql_intent.has_ranking:
                issues.append("순위 질문이지만 SQL에 ORDER BY/LIMIT 없음")

        # 비교 질문인데 비교 연산 없음
        if q_primary == QueryIntent.COMPARISON:
            if not sql_intent.has_comparison and len(sql_intent.columns_selected) < 2:
                warnings.append("비교 질문이지만 SQL에 비교 연산 또는 다중 컬럼 없음")

        # 집계 질문인데 집계 함수 없음
        if q_primary == QueryIntent.AGGREGATION:
            if not sql_intent.has_aggregation:
                warnings.append("집계 질문이지만 SQL에 집계 함수 없음")

        # 기술적 지표 질문인데 관련 컬럼 없음
        if q_primary == QueryIntent.TECHNICAL:
            tech_columns = {"rsi", "ma5", "ma20", "golden_cross", "dead_cross"}
            if not sql_intent.columns_selected.intersection(tech_columns):
                issues.append("기술적 지표 질문이지만 관련 컬럼 없음")

        # 3. 컬럼 존재 검사 (질문 키워드 기반)
        if "종가" in "".join(q_intent.keywords_found) or "가격" in "".join(q_intent.keywords_found):
            price_columns = {"close_price", "open_price", "high_price", "low_price", "adj_close"}
            if not sql_intent.columns_selected.intersection(price_columns):
                if sql_primary != QueryIntent.AGGREGATION:
                    warnings.append("가격 관련 질문이지만 가격 컬럼 없음")

        if "거래량" in "".join(q_intent.keywords_found):
            if "volume" not in sql_intent.columns_selected:
                warnings.append("거래량 질문이지만 volume 컬럼 없음")

        return issues, warnings

    def _calculate_alignment_score(
        self,
        q_intent: QuestionIntentResult,
        sql_intent: SQLIntentResult,
    ) -> float:
        """정합성 점수 계산 (0.0 ~ 1.0)"""
        score = 0.0

        # 1. 주요 의도 일치 (40%)
        if q_intent.primary_intent == sql_intent.primary_intent:
            score += 0.4
        elif sql_intent.primary_intent in q_intent.secondary_intents:
            score += 0.3
        elif q_intent.primary_intent == QueryIntent.UNKNOWN or sql_intent.primary_intent == QueryIntent.UNKNOWN:
            score += 0.2

        # 2. 질문 신뢰도 기반 가중 (20%)
        score += 0.2 * q_intent.confidence

        # 3. SQL 복잡성 적절성 (20%)
        # 단순 질문에 단순 SQL, 복잡 질문에 복잡 SQL이면 높은 점수
        q_complexity = len(q_intent.secondary_intents) + (1 if q_intent.confidence > 0.7 else 0)
        sql_complexity = len(sql_intent.operations)

        complexity_diff = abs(q_complexity - sql_complexity)
        if complexity_diff <= 1:
            score += 0.2
        elif complexity_diff <= 2:
            score += 0.1

        # 4. 컬럼 관련성 (20%)
        relevant_columns = 0
        for col in sql_intent.columns_selected:
            if col in self.column_intent:
                col_intent = self.column_intent[col]
                if col_intent == q_intent.primary_intent or col_intent in q_intent.secondary_intents:
                    relevant_columns += 1

        if sql_intent.columns_selected:
            column_relevance = relevant_columns / len(sql_intent.columns_selected)
            score += 0.2 * column_relevance
        else:
            score += 0.1  # 컬럼 정보 없으면 중립

        return min(1.0, score)


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton Instance
# ═══════════════════════════════════════════════════════════════════════════════

_checker: Optional[SemanticAlignmentChecker] = None


def get_semantic_checker() -> SemanticAlignmentChecker:
    """SemanticAlignmentChecker 싱글톤 반환"""
    global _checker
    if _checker is None:
        _checker = SemanticAlignmentChecker()
    return _checker

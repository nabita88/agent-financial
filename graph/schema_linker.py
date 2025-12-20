"""
Bidirectional Schema Linker Module

TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 기반 양방향 스키마 링킹 구현:
- Forward Linking: 질문에서 스키마 요소 추출
- Backward Linking: SQL에서 스키마 참조 추출 및 검증
- 스키마 환각(hallucination) 방지 (전체 오류의 26% 차지)

Usage:
    from graph.schema_linker import get_schema_linker

    linker = get_schema_linker()

    # Forward linking: 질문에서 스키마 요소 추출
    forward_result = linker.forward_link("삼성전자 2024-12-20 종가와 거래량")
    # → {"tables": ["v_stock_daily"], "columns": ["close_price", "volume", "stock_name"]}

    # Backward linking: SQL에서 스키마 참조 검증
    backward_result = linker.backward_link("SELECT close_price FROM v_stock_daily")
    # → {"valid": True, "tables": ["v_stock_daily"], "columns": ["close_price"]}

    # 양방향 병합 및 검증
    merged = linker.bidirectional_link(question, sql)
    # → {"valid": True, "linked_tables": [...], "linked_columns": [...], "issues": []}
"""
import os
import re
import logging
from typing import Dict, Any, List, Optional, Set, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Configuration
# ═══════════════════════════════════════════════════════════════════════════════

SCHEMA_LINKING_ENABLED = os.getenv("SCHEMA_LINKING_ENABLED", "1") == "1"


# ═══════════════════════════════════════════════════════════════════════════════
# Database Schema Definition (SSOT)
# ═══════════════════════════════════════════════════════════════════════════════

# 테이블/뷰 정의
SCHEMA_TABLES: Dict[str, Dict[str, Any]] = {
    "v_stock_daily": {
        "type": "view",
        "description": "주가 데이터 뷰 (stocks_kospi_kosdaq + technical_signals JOIN)",
        "columns": {
            "trade_date": {"type": "DATE", "description": "거래일"},
            "stock_name": {"type": "VARCHAR", "description": "종목명"},
            "stock_code": {"type": "VARCHAR", "description": "종목코드"},
            "market": {"type": "VARCHAR", "description": "시장 (KOSPI/KOSDAQ)"},
            "open_price": {"type": "DECIMAL", "description": "시가"},
            "high_price": {"type": "DECIMAL", "description": "고가"},
            "low_price": {"type": "DECIMAL", "description": "저가"},
            "close_price": {"type": "DECIMAL", "description": "종가"},
            "volume": {"type": "BIGINT", "description": "거래량"},
            "change_rate": {"type": "DECIMAL", "description": "등락률 (%)"},
            "volume_change_rate": {"type": "DECIMAL", "description": "거래량 변화율 (%)"},
            "rsi": {"type": "DECIMAL", "description": "RSI 지표"},
            "ma5": {"type": "DECIMAL", "description": "5일 이동평균"},
            "ma20": {"type": "DECIMAL", "description": "20일 이동평균"},
            "golden_cross": {"type": "BOOLEAN", "description": "골든크로스 발생"},
            "dead_cross": {"type": "BOOLEAN", "description": "데드크로스 발생"},
        },
        "primary_key": ["trade_date", "stock_code"],
    },
    "stocks_kospi_kosdaq": {
        "type": "table",
        "description": "주가 원본 테이블",
        "columns": {
            "id": {"type": "BIGINT", "description": "PK"},
            "date": {"type": "DATE", "description": "거래일"},
            "company": {"type": "VARCHAR", "description": "종목명"},
            "ticker": {"type": "VARCHAR", "description": "종목코드"},
            "market": {"type": "VARCHAR", "description": "시장"},
            "open_price": {"type": "DECIMAL", "description": "시가"},
            "high_price": {"type": "DECIMAL", "description": "고가"},
            "low_price": {"type": "DECIMAL", "description": "저가"},
            "adj_close": {"type": "DECIMAL", "description": "수정종가"},
            "volume": {"type": "BIGINT", "description": "거래량"},
        },
        "primary_key": ["id"],
    },
    "stock_peer_groups": {
        "type": "table",
        "description": "종목 마스터 (SSOT)",
        "columns": {
            "id": {"type": "BIGINT", "description": "PK"},
            "stock_code": {"type": "VARCHAR", "description": "종목코드"},
            "stock_name": {"type": "VARCHAR", "description": "종목명"},
            "market": {"type": "VARCHAR", "description": "시장"},
            "sector": {"type": "VARCHAR", "description": "업종"},
            "corp_code": {"type": "VARCHAR", "description": "기업코드 (DART)"},
            "create_date": {"type": "DATE", "description": "생성일"},
        },
        "primary_key": ["id"],
    },
    "technical_signals": {
        "type": "table",
        "description": "기술적 지표",
        "columns": {
            "id": {"type": "BIGINT", "description": "PK"},
            "date": {"type": "DATE", "description": "날짜"},
            "stock_code": {"type": "VARCHAR", "description": "종목코드"},
            "stock_name": {"type": "VARCHAR", "description": "종목명"},
            "rsi": {"type": "DECIMAL", "description": "RSI"},
            "ma5": {"type": "DECIMAL", "description": "5일 이동평균"},
            "ma20": {"type": "DECIMAL", "description": "20일 이동평균"},
            "golden_cross": {"type": "BOOLEAN", "description": "골든크로스"},
            "dead_cross": {"type": "BOOLEAN", "description": "데드크로스"},
        },
        "primary_key": ["id"],
    },
    "index_kospi_kosdaq": {
        "type": "table",
        "description": "시장 지수",
        "columns": {
            "id": {"type": "BIGINT", "description": "PK"},
            "date": {"type": "DATE", "description": "날짜"},
            "market": {"type": "VARCHAR", "description": "시장 (KOSPI/KOSDAQ)"},
            "close_value": {"type": "DECIMAL", "description": "종가"},
            "change_rate": {"type": "DECIMAL", "description": "등락률"},
        },
        "primary_key": ["id"],
    },
}

# 컬럼 별칭 매핑 (질문 → 실제 컬럼)
COLUMN_ALIASES: Dict[str, str] = {
    # 가격 관련
    "종가": "close_price",
    "마감가": "close_price",
    "시가": "open_price",
    "고가": "high_price",
    "저가": "low_price",
    "가격": "close_price",
    "주가": "close_price",
    "현재가": "close_price",
    # 거래량 관련
    "거래량": "volume",
    "체결량": "volume",
    "거래대금": "volume",
    "거래량변화": "volume_change_rate",
    "거래량증가": "volume_change_rate",
    # 등락률 관련
    "등락률": "change_rate",
    "수익률": "change_rate",
    "상승률": "change_rate",
    "하락률": "change_rate",
    "변동률": "change_rate",
    # 기술적 지표
    "rsi": "rsi",
    "RSI": "rsi",
    "이동평균": "ma20",
    "5일선": "ma5",
    "20일선": "ma20",
    "골든크로스": "golden_cross",
    "데드크로스": "dead_cross",
    "정배열": "golden_cross",
    "역배열": "dead_cross",
    # 기타
    "종목": "stock_name",
    "종목명": "stock_name",
    "종목코드": "stock_code",
    "코드": "stock_code",
    "날짜": "trade_date",
    "일자": "trade_date",
    "시장": "market",
    "코스피": "market",
    "코스닥": "market",
    "업종": "sector",
    "섹터": "sector",
}

# 테이블 별칭 매핑 (질문 → 실제 테이블)
TABLE_ALIASES: Dict[str, str] = {
    "주가": "v_stock_daily",
    "종목": "v_stock_daily",
    "주식": "v_stock_daily",
    "지수": "index_kospi_kosdaq",
    "코스피지수": "index_kospi_kosdaq",
    "코스닥지수": "index_kospi_kosdaq",
    "시장지수": "index_kospi_kosdaq",
    "기술적지표": "technical_signals",
    "기술지표": "technical_signals",
    "신호": "technical_signals",
}


# ═══════════════════════════════════════════════════════════════════════════════
# Data Structures
# ═══════════════════════════════════════════════════════════════════════════════


@dataclass
class ForwardLinkResult:
    """Forward linking 결과"""
    tables: Set[str] = field(default_factory=set)
    columns: Set[str] = field(default_factory=set)
    keywords_found: List[str] = field(default_factory=list)
    suggested_view: str = "v_stock_daily"


@dataclass
class BackwardLinkResult:
    """Backward linking 결과"""
    valid: bool = True
    tables: Set[str] = field(default_factory=set)
    columns: Set[str] = field(default_factory=set)
    invalid_tables: Set[str] = field(default_factory=set)
    invalid_columns: Set[str] = field(default_factory=set)
    issues: List[str] = field(default_factory=list)


@dataclass
class BidirectionalLinkResult:
    """양방향 링킹 결과"""
    valid: bool = True
    linked_tables: Set[str] = field(default_factory=set)
    linked_columns: Set[str] = field(default_factory=set)
    forward_result: Optional[ForwardLinkResult] = None
    backward_result: Optional[BackwardLinkResult] = None
    issues: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "linked_tables": list(self.linked_tables),
            "linked_columns": list(self.linked_columns),
            "issues": self.issues,
            "recommendations": self.recommendations,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# SchemaLinker Class
# ═══════════════════════════════════════════════════════════════════════════════

class SchemaLinker:
    """
    양방향 스키마 링커

    TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
    1. Forward Linking: 질문에서 스키마 요소 추출
       - 키워드 기반 테이블/컬럼 식별
       - 별칭 매핑 적용
    2. Backward Linking: SQL에서 스키마 참조 검증
       - SQL 파싱하여 테이블/컬럼 추출
       - 실제 스키마와 비교
    3. 병합 및 검증: 양방향 결과 통합
       - 불일치 감지 및 경고
       - 권장 사항 생성

    설정:
        SCHEMA_LINKING_ENABLED: 활성화 (기본 True)
    """

    def __init__(self, enabled: bool = SCHEMA_LINKING_ENABLED):
        self.enabled = enabled
        self.schema = SCHEMA_TABLES
        self.column_aliases = COLUMN_ALIASES
        self.table_aliases = TABLE_ALIASES

        # 모든 유효한 테이블/컬럼 집합 (빠른 검증용)
        self._valid_tables = set(self.schema.keys())
        self._valid_columns = self._build_valid_columns()
        self._table_columns = self._build_table_columns()

    def _build_valid_columns(self) -> Set[str]:
        """모든 유효한 컬럼 집합 생성"""
        columns = set()
        for table_info in self.schema.values():
            columns.update(table_info.get("columns", {}).keys())
        return columns

    def _build_table_columns(self) -> Dict[str, Set[str]]:
        """테이블별 컬럼 집합 생성"""
        result = {}
        for table_name, table_info in self.schema.items():
            result[table_name] = set(table_info.get("columns", {}).keys())
        return result

    def is_enabled(self) -> bool:
        """스키마 링킹 활성화 여부"""
        return self.enabled

    # ═══════════════════════════════════════════════════════════════════════════
    # Forward Linking (질문 → 스키마)
    # ═══════════════════════════════════════════════════════════════════════════

    def forward_link(self, question: str) -> ForwardLinkResult:
        """
        질문에서 스키마 요소 추출 (Forward Linking)

        Args:
            question: 사용자 질문

        Returns:
            ForwardLinkResult with tables, columns, keywords
        """
        result = ForwardLinkResult()
        question_lower = question.lower()

        # 1. 키워드로 컬럼 식별
        for keyword, column in self.column_aliases.items():
            if keyword.lower() in question_lower:
                result.columns.add(column)
                result.keywords_found.append(keyword)

        # 2. 키워드로 테이블 식별
        for keyword, table in self.table_aliases.items():
            if keyword.lower() in question_lower:
                result.tables.add(table)

        # 3. 기본 테이블 결정
        if not result.tables:
            # 지수 관련 키워드가 있으면 index 테이블
            if any(kw in question_lower for kw in ["지수", "kospi", "kosdaq", "코스피", "코스닥"]):
                if "종목" not in question_lower and "주가" not in question_lower:
                    result.tables.add("index_kospi_kosdaq")
                    result.suggested_view = "index_kospi_kosdaq"

            # 기술적 지표 키워드
            if any(kw in question_lower for kw in ["골든크로스", "데드크로스", "rsi", "이동평균"]):
                result.tables.add("v_stock_daily")  # 뷰에 포함됨

            # 기본: v_stock_daily
            if not result.tables:
                result.tables.add("v_stock_daily")

        # 4. 기본 컬럼 추가 (테이블에 따라)
        if "v_stock_daily" in result.tables:
            result.columns.add("stock_name")  # 항상 필요
            if not result.columns.intersection({"close_price", "volume", "change_rate"}):
                result.columns.add("close_price")  # 기본값

        logger.debug(
            f"[SchemaLinker] Forward link: "
            f"tables={result.tables}, columns={result.columns}"
        )

        return result

    # ═══════════════════════════════════════════════════════════════════════════
    # Backward Linking (SQL → 스키마)
    # ═══════════════════════════════════════════════════════════════════════════

    def backward_link(self, sql: str) -> BackwardLinkResult:
        """
        SQL에서 스키마 참조 추출 및 검증 (Backward Linking)

        Args:
            sql: SQL 쿼리

        Returns:
            BackwardLinkResult with validation status and extracted elements
        """
        result = BackwardLinkResult()

        if not sql:
            result.valid = False
            result.issues.append("SQL이 비어있습니다")
            return result

        sql_upper = sql.upper()

        # 1. 테이블 추출 (FROM, JOIN 절)
        tables = self._extract_tables_from_sql(sql)
        for table in tables:
            if table in self._valid_tables:
                result.tables.add(table)
            else:
                result.invalid_tables.add(table)
                result.issues.append(f"존재하지 않는 테이블: {table}")

        # 2. 컬럼 추출 (SELECT, WHERE, ORDER BY 등)
        columns = self._extract_columns_from_sql(sql)
        for column in columns:
            # 플레이스홀더 무시
            if column.startswith(":"):
                continue
            # 집계 함수 결과 무시
            if column in ("COUNT", "SUM", "AVG", "MAX", "MIN"):
                continue

            if column in self._valid_columns:
                result.columns.add(column)
            else:
                # 테이블 prefix가 있는 경우 (예: s.close_price)
                clean_column = column.split(".")[-1] if "." in column else column
                if clean_column in self._valid_columns:
                    result.columns.add(clean_column)
                else:
                    result.invalid_columns.add(column)
                    result.issues.append(f"존재하지 않는 컬럼: {column}")

        # 3. 테이블-컬럼 일치성 검증
        for table in result.tables:
            table_cols = self._table_columns.get(table, set())
            for col in result.columns:
                if col not in table_cols and col in self._valid_columns:
                    # 다른 테이블에 있는 컬럼인지 확인
                    found_in = [t for t, cols in self._table_columns.items() if col in cols]
                    if found_in and table not in found_in:
                        result.issues.append(
                            f"컬럼 '{col}'은 '{table}'에 없음 ('{found_in[0]}'에 존재)"
                        )

        # 4. 결과 판정
        result.valid = len(result.invalid_tables) == 0 and len(result.invalid_columns) == 0

        logger.debug(
            f"[SchemaLinker] Backward link: "
            f"valid={result.valid}, tables={result.tables}, columns={result.columns}"
        )

        return result

    def _extract_tables_from_sql(self, sql: str) -> Set[str]:
        """SQL에서 테이블명 추출"""
        tables = set()
        sql_lower = sql.lower()

        # FROM 절
        from_match = re.search(r'\bfrom\s+(\w+)', sql_lower)
        if from_match:
            tables.add(from_match.group(1))

        # JOIN 절
        join_matches = re.findall(r'\bjoin\s+(\w+)', sql_lower)
        tables.update(join_matches)

        return tables

    def _extract_columns_from_sql(self, sql: str) -> Set[str]:
        """SQL에서 컬럼명 추출"""
        columns = set()

        # SELECT 절에서 추출
        select_match = re.search(r'select\s+(.+?)\s+from', sql, re.IGNORECASE | re.DOTALL)
        if select_match:
            select_part = select_match.group(1)
            # 컬럼 분리
            for part in select_part.split(","):
                part = part.strip()
                # 별칭 제거 (AS ...)
                if " as " in part.lower():
                    part = part.lower().split(" as ")[0].strip()
                # 테이블 prefix 제거 (t.column -> column)
                if "." in part:
                    part = part.split(".")[-1]
                # 함수 내부 컬럼 추출 (COUNT(column) -> column)
                func_match = re.search(r'\w+\((\w+)\)', part)
                if func_match:
                    columns.add(func_match.group(1))
                elif part and part != "*":
                    columns.add(part.strip())

        # WHERE 절에서 추출
        where_match = re.search(r'\bwhere\s+(.+?)(?:\bgroup\b|\border\b|\blimit\b|$)', sql, re.IGNORECASE | re.DOTALL)
        if where_match:
            where_part = where_match.group(1)
            # 컬럼명 패턴 (알파벳/언더스코어로 시작, 비교연산자 앞)
            col_matches = re.findall(r'(\w+)\s*(?:=|>|<|>=|<=|!=|LIKE|IN|BETWEEN)', where_part, re.IGNORECASE)
            for col in col_matches:
                if "." in col:
                    col = col.split(".")[-1]
                if col.lower() not in ("and", "or", "not"):
                    columns.add(col)

        # ORDER BY 절에서 추출
        order_match = re.search(r'\border\s+by\s+(\w+)', sql, re.IGNORECASE)
        if order_match:
            col = order_match.group(1)
            if "." in col:
                col = col.split(".")[-1]
            columns.add(col)

        return columns

    # ═══════════════════════════════════════════════════════════════════════════
    # Bidirectional Linking (양방향 통합)
    # ═══════════════════════════════════════════════════════════════════════════

    def bidirectional_link(
        self,
        question: str,
        sql: str,
    ) -> BidirectionalLinkResult:
        """
        양방향 스키마 링킹: Forward + Backward 결합

        Args:
            question: 사용자 질문
            sql: 생성된 SQL

        Returns:
            BidirectionalLinkResult with merged validation
        """
        result = BidirectionalLinkResult()

        # 1. Forward linking
        forward = self.forward_link(question)
        result.forward_result = forward

        # 2. Backward linking
        backward = self.backward_link(sql)
        result.backward_result = backward

        # 3. 결과 병합
        result.linked_tables = forward.tables.union(backward.tables)
        result.linked_columns = forward.columns.union(backward.columns)

        # 4. 검증
        result.issues.extend(backward.issues)

        # 5. Forward에서 예상했지만 SQL에 없는 컬럼 확인
        expected_but_missing = forward.columns - backward.columns
        if expected_but_missing:
            for col in expected_but_missing:
                result.recommendations.append(
                    f"질문에서 '{col}' 참조가 예상되지만 SQL에 없음"
                )

        # 6. SQL에 있지만 Forward에서 예상하지 못한 컬럼
        unexpected_columns = backward.columns - forward.columns
        if unexpected_columns:
            # 이것은 경고가 아닌 정보 수준
            logger.debug(f"[SchemaLinker] SQL에 추가 컬럼: {unexpected_columns}")

        # 7. 최종 유효성 판단
        result.valid = backward.valid

        logger.info(
            f"[SchemaLinker] Bidirectional link: "
            f"valid={result.valid}, issues={len(result.issues)}"
        )

        return result

    # ═══════════════════════════════════════════════════════════════════════════
    # Validation Helpers
    # ═══════════════════════════════════════════════════════════════════════════

    def validate_sql(self, sql: str) -> Tuple[bool, List[str]]:
        """
        SQL 스키마 검증 (간단 버전)

        Returns:
            (valid, issues)
        """
        backward = self.backward_link(sql)
        return backward.valid, backward.issues


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton Instance
# ═══════════════════════════════════════════════════════════════════════════════

_linker: Optional[SchemaLinker] = None


def get_schema_linker() -> SchemaLinker:
    """SchemaLinker 싱글톤 반환"""
    global _linker
    if _linker is None:
        _linker = SchemaLinker()
    return _linker

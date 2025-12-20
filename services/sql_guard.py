"""
SQL Guard Module - 1선 방어: Parameter Injection

LLM이 생성한 SQL을 검증하고, canonical params로만 실행하는 보안 계층.

핵심 원칙:
1. LLM SQL에 날짜/종목코드 리터럴이 포함되면 거부
2. 반드시 placeholder를 사용하도록 강제
3. SELECT만 허용, DDL/DML 금지
4. 다중 statement 금지

Usage:
    from services.sql_guard import validate_llm_sql, run_sql_with_forced_params

    # Step 1: Validate LLM-generated SQL
    ok, reasons = validate_llm_sql(
        sql="SELECT * FROM stock_daily WHERE trade_date = :trade_date",
        required_placeholders={":trade_date"}
    )

    # Step 2: Execute with canonical params only
    if ok:
        rows = run_sql_with_forced_params(sql, {"trade_date": "2024-12-10"})
"""
import re
from typing import Tuple, List, Set, Dict, Any, Optional
from sqlalchemy import text
from database.connection import get_db_session


# ═══════════════════════════════════════════════════════════════════════════
# SQL Validation Patterns
# ═══════════════════════════════════════════════════════════════════════════

# 날짜 리터럴 패턴 (SQL 내 직접 포함 금지)
DATE_LITERAL_PATTERNS = [
    r"'\d{4}-\d{2}-\d{2}'",           # '2025-12-06'
    r"'\d{4}\.\d{2}\.\d{2}'",         # '2025.12.06'
    r"'\d{4}/\d{2}/\d{2}'",           # '2025/12/06'
    r"'\d{2}/\d{2}'",                 # '12/06'
    r"'\d{2}-\d{2}'",                 # '12-06'
    r"'\d{1,2}월\s*\d{1,2}일'",       # '12월 6일'
    r"'\d{4}년\s*\d{1,2}월\s*\d{1,2}일'",  # '2025년 12월 6일'
    r"\b\d{4}-\d{2}-\d{2}\b",         # 2025-12-06 (unquoted)
    r"\b\d{4}\.\d{2}\.\d{2}\b",       # 2025.12.06 (unquoted)
]

# 6자리 종목코드 리터럴 패턴 (SQL 내 직접 포함 금지)
STOCK_CODE_LITERAL_PATTERNS = [
    r"'\d{6}'",                        # '005930'
    r'"\d{6}"',                        # "005930"
    r"=\s*\d{6}\b",                    # = 005930
    r"IN\s*\([^)]*\d{6}[^)]*\)",      # IN (005930, 017670)
]

# DDL/DML 금지 키워드
FORBIDDEN_KEYWORDS = [
    r"\bINSERT\b",
    r"\bUPDATE\b",
    r"\bDELETE\b",
    r"\bDROP\b",
    r"\bALTER\b",
    r"\bCREATE\b",
    r"\bTRUNCATE\b",
    r"\bGRANT\b",
    r"\bREVOKE\b",
    r"\bEXEC\b",
    r"\bEXECUTE\b",
]


def validate_llm_sql(
    sql: str,
    required_placeholders: Optional[Set[str]] = None,
    strict_mode: bool = True
) -> Tuple[bool, List[str]]:
    """
    LLM이 생성한 SQL을 검증한다.

    [1선 방어 핵심 함수]

    검증 항목:
    1. 단일 SELECT만 허용 (SELECT로 시작)
    2. 세미콜론/다중 statement 금지
    3. DDL/DML 키워드 금지 (INSERT/UPDATE/DELETE/DROP/ALTER/CREATE)
    4. 날짜 리터럴 패턴 포함 시 실패
    5. 6자리 종목코드 리터럴 포함 시 실패
    6. required placeholders 미포함 시 실패

    Args:
        sql: LLM이 생성한 SQL 문자열
        required_placeholders: 필수 placeholder 집합 (e.g., {":trade_date", ":stock_code"})
        strict_mode: True면 모든 검사 적용, False면 placeholder 검사만 스킵

    Returns:
        (ok: bool, reasons: List[str])
        - ok: 검증 통과 여부
        - reasons: 실패 사유 목록
    """
    reasons = []
    sql_upper = sql.upper().strip()
    sql_normalized = sql.strip()

    # 1. 빈 SQL 체크
    if not sql_normalized:
        reasons.append("SQL이 비어있습니다")
        return False, reasons

    # 2. SELECT로 시작하는지 확인
    if not sql_upper.startswith("SELECT"):
        reasons.append(f"SELECT로 시작하지 않음: {sql_upper[:50]}...")
        return False, reasons

    # 3. 세미콜론/다중 statement 체크
    # 문자열 리터럴 내부의 세미콜론은 제외해야 하므로 단순 체크
    # 간단히: SQL에 ';' 가 있고, 그 뒤에 공백 아닌 문자가 있으면 다중 statement
    semicolon_split = sql_normalized.split(';')
    if len(semicolon_split) > 1:
        # 마지막 부분이 공백만 있으면 OK (trailing semicolon)
        for part in semicolon_split[1:]:
            if part.strip():
                reasons.append("다중 statement 감지 (세미콜론 이후 추가 SQL)")
                return False, reasons

    # 4. DDL/DML 금지 키워드 체크
    for pattern in FORBIDDEN_KEYWORDS:
        if re.search(pattern, sql_upper):
            keyword = re.search(pattern, sql_upper).group()
            reasons.append(f"금지 키워드 감지: {keyword}")
            return False, reasons

    # 5. 날짜 리터럴 체크
    for pattern in DATE_LITERAL_PATTERNS:
        match = re.search(pattern, sql_normalized, re.IGNORECASE)
        if match:
            reasons.append(f"날짜 리터럴 감지: {match.group()} (placeholder 사용 필요)")
            return False, reasons

    # 6. 종목코드 리터럴 체크
    for pattern in STOCK_CODE_LITERAL_PATTERNS:
        match = re.search(pattern, sql_normalized, re.IGNORECASE)
        if match:
            reasons.append(f"종목코드 리터럴 감지: {match.group()} (placeholder 사용 필요)")
            return False, reasons

    # 7. Required placeholders 체크
    if required_placeholders and strict_mode:
        for placeholder in required_placeholders:
            # :trade_date 형식 체크
            placeholder_pattern = placeholder if placeholder.startswith(':') else f':{placeholder}'
            if placeholder_pattern not in sql_normalized:
                reasons.append(f"필수 placeholder 누락: {placeholder_pattern}")

    if reasons:
        return False, reasons

    return True, []


def run_sql_with_forced_params(
    sql: str,
    params: Dict[str, Any],
    fetch_all: bool = True,
    max_rows: int = 1000
) -> List[Dict[str, Any]]:
    """
    검증된 SQL을 canonical params로만 실행한다.

    [1선 방어 핵심 함수]

    Args:
        sql: validate_llm_sql을 통과한 SQL
        params: parse_canonical_params에서 얻은 파라미터 딕셔너리
        fetch_all: True면 전체 결과, False면 첫 행만
        max_rows: 최대 반환 행 수 (기본 1000)

    Returns:
        List[Dict]: 조회 결과
    """
    results = []

    try:
        with get_db_session() as session:
            # SQLAlchemy text() + bind params 사용 (SQL Injection 방지)
            stmt = text(sql)
            result = session.execute(stmt, params)

            if fetch_all:
                rows = result.fetchmany(max_rows)
            else:
                row = result.fetchone()
                rows = [row] if row else []

            # Row를 Dict로 변환
            columns = result.keys()
            for row in rows:
                results.append(dict(zip(columns, row)))

    except Exception as e:
        # SQL 실행 오류는 상위에서 처리
        raise SQLExecutionError(f"SQL 실행 오류: {e}", original_error=e)

    return results


class SQLExecutionError(Exception):
    """SQL 실행 오류"""
    def __init__(self, message: str, original_error: Optional[Exception] = None):
        super().__init__(message)
        self.original_error = original_error


class ParamInjectionViolation(Exception):
    """파라미터 인젝션 위반 오류"""
    def __init__(self, reasons: List[str]):
        self.reasons = reasons
        super().__init__(f"PARAM_INJECTION_VIOLATION: {', '.join(reasons)}")


# ═══════════════════════════════════════════════════════════════════════════
# Task별 Required Placeholders 정의
# ═══════════════════════════════════════════════════════════════════════════

TASK_REQUIRED_PLACEHOLDERS = {
    "task1": {":trade_date", ":stock_code"},          # 단일종목 단일일 조회
    "task2": {":trade_date"},                          # 조건검색 (날짜 고정)
    "task3_single": {":trade_date"},                   # 단일일 신호
    "task3_range": {":start_date", ":end_date"},       # 기간 신호
    "task3_stock": {":start_date", ":end_date", ":stock_code"},  # 특정 종목 기간 분석
    "task6": {":trade_date", ":stock_codes"},          # 종목 비교
    "task7": {":trade_date", ":index_code"},           # 지수 조회
    "task8": {":trade_date", ":stock_code"},           # 시장평균 비교
}


def get_required_placeholders(task_type: str) -> Set[str]:
    """
    Task 유형에 따른 필수 placeholder 집합 반환.

    Args:
        task_type: "task1", "task2", "task3_single", "task3_range", etc.

    Returns:
        필수 placeholder 집합
    """
    return TASK_REQUIRED_PLACEHOLDERS.get(task_type, set())


# ═══════════════════════════════════════════════════════════════════════════
# LLM SQL 응답 파싱
# ═══════════════════════════════════════════════════════════════════════════

def parse_llm_sql_response(response: str) -> Optional[Dict[str, Any]]:
    """
    LLM의 SQL 응답을 파싱한다.

    Expected format:
    {"sql": "SELECT ...", "dialect": "mariadb", "notes": "..."}

    Args:
        response: LLM 응답 문자열

    Returns:
        파싱된 딕셔너리 또는 None
    """
    import json

    # JSON 블록 추출 시도
    try:
        # 순수 JSON인 경우
        if response.strip().startswith('{'):
            return json.loads(response.strip())

        # ```json ... ``` 블록 추출
        json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
        if json_match:
            return json.loads(json_match.group(1))

        # { ... } 블록 추출
        brace_match = re.search(r'\{[^{}]*"sql"\s*:\s*"[^"]*"[^{}]*\}', response, re.DOTALL)
        if brace_match:
            return json.loads(brace_match.group())

    except json.JSONDecodeError:
        pass

    return None


def extract_sql_from_response(response: str) -> Optional[str]:
    """
    LLM 응답에서 SQL만 추출한다.

    Args:
        response: LLM 응답 문자열

    Returns:
        SQL 문자열 또는 None
    """
    parsed = parse_llm_sql_response(response)
    if parsed and "sql" in parsed:
        return parsed["sql"]

    # Fallback: SELECT로 시작하는 부분 추출
    select_match = re.search(r'(SELECT\s+.+?)(?:;|$)', response, re.IGNORECASE | re.DOTALL)
    if select_match:
        return select_match.group(1).strip()

    return None


# ═══════════════════════════════════════════════════════════════════════════
# Schema Validation (양방향 스키마 링킹)
# ═══════════════════════════════════════════════════════════════════════════

def validate_sql_schema(
    sql: str,
    question: Optional[str] = None,
) -> Tuple[bool, List[str]]:
    """
    SQL의 스키마 참조를 검증한다.

    [양방향 스키마 링킹]

    검증 항목:
    1. 테이블/뷰 존재 여부
    2. 컬럼 존재 여부
    3. (옵션) 질문과의 의미적 일치

    Args:
        sql: 검증할 SQL
        question: 원본 질문 (양방향 링킹용, 옵션)

    Returns:
        (ok: bool, reasons: List[str])
    """
    try:
        from graph.schema_linker import get_schema_linker

        linker = get_schema_linker()

        if not linker.is_enabled():
            return True, []

        if question:
            # 양방향 링킹
            result = linker.bidirectional_link(question, sql)
            if not result.valid:
                return False, result.issues
            return True, []
        else:
            # Backward 링킹만
            valid, issues = linker.validate_sql(sql)
            return valid, issues

    except ImportError:
        # schema_linker 모듈 없으면 스킵
        return True, []
    except Exception as e:
        # 스키마 검증 실패해도 SQL 실행은 허용 (경고만)
        return True, [f"스키마 검증 중 오류: {e}"]


def validate_llm_sql_with_schema(
    sql: str,
    required_placeholders: Optional[Set[str]] = None,
    question: Optional[str] = None,
    strict_mode: bool = True,
) -> Tuple[bool, List[str]]:
    """
    LLM SQL을 검증한다 (1선 방어 + 스키마 검증).

    [확장된 검증 함수]

    검증 항목:
    1. 기존 validate_llm_sql 검증
    2. 스키마 참조 검증 (양방향 스키마 링킹)

    Args:
        sql: LLM이 생성한 SQL
        required_placeholders: 필수 placeholder 집합
        question: 원본 질문 (스키마 링킹용)
        strict_mode: 엄격 모드

    Returns:
        (ok: bool, reasons: List[str])
    """
    # 1. 기존 검증
    ok, reasons = validate_llm_sql(sql, required_placeholders, strict_mode)

    if not ok:
        return ok, reasons

    # 2. 스키마 검증
    schema_ok, schema_reasons = validate_sql_schema(sql, question)

    if not schema_ok:
        reasons.extend(schema_reasons)
        return False, reasons

    return True, reasons

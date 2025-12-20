"""
SQL Self-Debugger Module

TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 기반 Self-Debugging 구현:
- SQL 실행 오류 시 LLM에게 오류 분석 및 수정 요청
- 최대 1-2회 재시도 후 fallback
- 1선 방어(sql_guard) 검증 통합

Usage:
    from graph.sql_debugger import get_sql_debugger, SQLSelfDebugger

    debugger = get_sql_debugger()
    result = debugger.debug_and_fix(
        question="삼성전자 2024-12-20 종가",
        sql="SELECT close_price FROM stocks WHERE stock_name = '삼성전자'",
        error="column 'close_price' doesn't exist",
        task_type="task1",
        canonical_params={"stock_name": "삼성전자", "trade_date": "2024-12-20"}
    )
"""
import os
import re
import json
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, field
from .openai_compat import OpenAI, create_openai_client

from .logging_config import setup_agent_logger
from services.sql_guard import (
    validate_llm_sql,
    run_sql_with_forced_params,
    get_required_placeholders,
    SQLExecutionError,
)

logger = setup_agent_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Configuration
# ═══════════════════════════════════════════════════════════════════════════════

SQL_SELF_DEBUG_ENABLED = os.getenv("SQL_SELF_DEBUG_ENABLED", "1") == "1"
SQL_SELF_DEBUG_MAX_RETRIES = int(os.getenv("SQL_SELF_DEBUG_MAX_RETRIES", "2"))
SQL_SELF_DEBUG_MODEL = os.getenv("SQL_SELF_DEBUG_MODEL", "gpt-4o-mini")
SQL_SELF_DEBUG_TEMPERATURE = float(os.getenv("SQL_SELF_DEBUG_TEMPERATURE", "0.2"))


# ═══════════════════════════════════════════════════════════════════════════════
# Prompts
# ═══════════════════════════════════════════════════════════════════════════════

SQL_DEBUG_SYSTEM_PROMPT = """You are a SQL debugging expert for a Korean stock market database.

Your task is to analyze SQL errors and fix them.

[DATABASE SCHEMA]
Tables:
- stocks_kospi_kosdaq: date, stock_code, stock_name, market, open_price, high_price, low_price, close_price, adj_close, volume, change_rate
- stock_peer_groups: stock_code, stock_name, market, sector, corp_code
- technical_signals: date, stock_code, rsi, ma5, ma20, golden_cross, dead_cross
- index_kospi_kosdaq: date, market, close_value, change_rate

Views:
- v_stock_daily: JOIN of stocks_kospi_kosdaq + stock_peer_groups (stock_name, stock_code, market, date, close_price, volume, change_rate, sector, ...)

[RULES]
1. You MUST use placeholders for dates and stock codes:
   - :trade_date, :start_date, :end_date for dates
   - :stock_code, :stock_codes for stock codes
   - :stock_name for stock names (when filtering)
   - :market for market filter (KOSPI/KOSDAQ)

2. NEVER use literal date values like '2024-12-20'
3. NEVER use literal stock codes like '005930'
4. Only generate SELECT statements
5. Use v_stock_daily view for most queries (already JOINed)

[OUTPUT FORMAT]
Return ONLY a JSON object:
{"sql": "SELECT ... WHERE trade_date = :trade_date ...", "explanation": "Fixed X by Y"}
"""

SQL_DEBUG_USER_PROMPT = """[ORIGINAL QUESTION]
{question}

[FAILED SQL]
{sql}

[ERROR MESSAGE]
{error}

[AVAILABLE PARAMETERS]
{params}

Analyze the error and generate a corrected SQL query.
Remember: Use placeholders (:trade_date, :stock_code, etc.) instead of literal values.
"""


# ═══════════════════════════════════════════════════════════════════════════════
# Data Structures
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class DebugAttempt:
    """Single debug attempt record"""
    attempt_number: int
    original_sql: str
    error: str
    fixed_sql: Optional[str]
    explanation: Optional[str]
    validation_passed: bool
    validation_reasons: List[str] = field(default_factory=list)
    execution_success: bool = False
    execution_error: Optional[str] = None


@dataclass
class DebugResult:
    """Overall debug result"""
    success: bool
    final_sql: Optional[str]
    results: List[Dict[str, Any]] = field(default_factory=list)
    attempts: List[DebugAttempt] = field(default_factory=list)
    total_attempts: int = 0
    error: Optional[str] = None
    used_fallback: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "final_sql": self.final_sql,
            "results_count": len(self.results),
            "total_attempts": self.total_attempts,
            "error": self.error,
            "used_fallback": self.used_fallback,
            "attempts": [
                {
                    "attempt": a.attempt_number,
                    "fixed_sql": a.fixed_sql[:100] + "..." if a.fixed_sql and len(a.fixed_sql) > 100 else a.fixed_sql,
                    "validation_passed": a.validation_passed,
                    "execution_success": a.execution_success,
                }
                for a in self.attempts
            ]
        }


# ═══════════════════════════════════════════════════════════════════════════════
# SQLSelfDebugger Class
# ═══════════════════════════════════════════════════════════════════════════════

class SQLSelfDebugger:
    """
    SQL Self-Debugging Agent

    TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
    1. SQL 실행 오류 분석
    2. LLM으로 수정된 SQL 생성
    3. 1선 방어(sql_guard) 검증
    4. 최대 2회 재시도
    5. 실패 시 fallback 사용

    Integration:
    - TaskExecutor에서 SQL 실행 오류 시 호출
    - 성공 시 수정된 SQL로 재실행
    - 실패 시 기존 fallback 로직 사용
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = SQL_SELF_DEBUG_MODEL,
        max_retries: int = SQL_SELF_DEBUG_MAX_RETRIES,
        enabled: bool = SQL_SELF_DEBUG_ENABLED,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self.max_retries = max_retries
        self.enabled = enabled
        self._client: Optional[OpenAI] = None

        if not self.api_key:
            logger.warning("[SQLSelfDebugger] OpenAI API 키 없음 - 비활성화됨")
            self.enabled = False

    @property
    def client(self) -> Optional[OpenAI]:
        """Lazy initialization"""
        if self._client is None and self.api_key:
            self._client = create_openai_client(self.api_key, log=logger)
        return self._client

    def is_enabled(self) -> bool:
        """Self-debugging 활성화 여부"""
        return self.enabled and self.client is not None

    def analyze_error(self, error: str) -> Dict[str, Any]:
        """
        오류 유형 분석

        Returns:
            {
                "error_type": "column_not_found" | "table_not_found" | "syntax" | "constraint" | "unknown",
                "details": str,
                "recoverable": bool
            }
        """
        error_lower = error.lower()

        # Column not found
        if "column" in error_lower and ("not found" in error_lower or "doesn't exist" in error_lower or "unknown" in error_lower):
            return {
                "error_type": "column_not_found",
                "details": error,
                "recoverable": True,
            }

        # Table not found
        if "table" in error_lower and ("not found" in error_lower or "doesn't exist" in error_lower):
            return {
                "error_type": "table_not_found",
                "details": error,
                "recoverable": True,
            }

        # Syntax error
        if "syntax" in error_lower or "parse" in error_lower:
            return {
                "error_type": "syntax",
                "details": error,
                "recoverable": True,
            }

        # Constraint violation
        if "constraint" in error_lower or "duplicate" in error_lower:
            return {
                "error_type": "constraint",
                "details": error,
                "recoverable": False,
            }

        # Data type error
        if "type" in error_lower or "cast" in error_lower or "convert" in error_lower:
            return {
                "error_type": "data_type",
                "details": error,
                "recoverable": True,
            }

        return {
            "error_type": "unknown",
            "details": error,
            "recoverable": True,
        }

    def fix_sql(
        self,
        question: str,
        sql: str,
        error: str,
        canonical_params: Dict[str, Any],
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        LLM으로 SQL 수정

        Args:
            question: 원본 사용자 질문
            sql: 실패한 SQL
            error: 오류 메시지
            canonical_params: 사용 가능한 파라미터

        Returns:
            (fixed_sql, explanation) 또는 (None, None)
        """
        if not self.client:
            return None, None

        # Format params for prompt
        params_str = json.dumps(canonical_params, ensure_ascii=False, indent=2)

        prompt = SQL_DEBUG_USER_PROMPT.format(
            question=question,
            sql=sql,
            error=error,
            params=params_str,
        )

        try:
            logger.info(f"[SQLSelfDebugger] LLM 수정 요청: model={self.model}")

            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SQL_DEBUG_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=500,
                temperature=SQL_SELF_DEBUG_TEMPERATURE,
            )

            content = response.choices[0].message.content.strip()
            logger.debug(f"[SQLSelfDebugger] LLM 응답: {content[:200]}...")

            # Parse JSON response
            result = self._parse_fix_response(content)
            if result:
                return result.get("sql"), result.get("explanation")

            return None, None

        except Exception as e:
            logger.error(f"[SQLSelfDebugger] LLM 호출 오류: {e}")
            return None, None

    def _parse_fix_response(self, response: str) -> Optional[Dict[str, Any]]:
        """LLM 응답에서 JSON 파싱"""
        try:
            # Try direct JSON parse
            if response.strip().startswith('{'):
                return json.loads(response.strip())

            # Try extracting JSON from markdown code block
            json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(1))

            # Try finding JSON object in text
            brace_match = re.search(r'\{[^{}]*"sql"\s*:\s*"[^"]*"[^{}]*\}', response, re.DOTALL)
            if brace_match:
                return json.loads(brace_match.group())

        except json.JSONDecodeError as e:
            logger.warning(f"[SQLSelfDebugger] JSON 파싱 실패: {e}")

        return None

    def debug_and_fix(
        self,
        question: str,
        sql: str,
        error: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> DebugResult:
        """
        Self-Debugging 메인 루프

        Flow:
        1. 오류 분석 (recoverable 여부 확인)
        2. LLM으로 수정 SQL 생성
        3. 1선 방어 검증 (validate_llm_sql)
        4. SQL 실행 시도
        5. 실패 시 재시도 (최대 max_retries회)

        Args:
            question: 원본 사용자 질문
            sql: 실패한 SQL
            error: 오류 메시지
            task_type: Task 유형 ("task1", "task2", etc.)
            canonical_params: 실행 시 사용할 파라미터

        Returns:
            DebugResult
        """
        attempts: List[DebugAttempt] = []

        # Check if enabled
        if not self.is_enabled():
            logger.info("[SQLSelfDebugger] 비활성화됨 - 바로 실패 반환")
            return DebugResult(
                success=False,
                final_sql=None,
                error="Self-debugging disabled",
                used_fallback=True,
            )

        # Analyze error
        error_analysis = self.analyze_error(error)
        if not error_analysis["recoverable"]:
            logger.warning(f"[SQLSelfDebugger] 복구 불가 오류: {error_analysis['error_type']}")
            return DebugResult(
                success=False,
                final_sql=None,
                error=f"Non-recoverable error: {error_analysis['error_type']}",
                used_fallback=True,
            )

        current_sql = sql
        current_error = error

        for attempt_num in range(1, self.max_retries + 1):
            logger.info(f"[SQLSelfDebugger] 시도 {attempt_num}/{self.max_retries}")

            # Step 1: LLM fix
            fixed_sql, explanation = self.fix_sql(
                question=question,
                sql=current_sql,
                error=current_error,
                canonical_params=canonical_params,
            )

            attempt = DebugAttempt(
                attempt_number=attempt_num,
                original_sql=current_sql,
                error=current_error,
                fixed_sql=fixed_sql,
                explanation=explanation,
                validation_passed=False,
            )

            if not fixed_sql:
                logger.warning(f"[SQLSelfDebugger] 시도 {attempt_num}: LLM 수정 실패")
                attempts.append(attempt)
                continue

            # Step 2: Validate with sql_guard (1선 방어)
            required_placeholders = get_required_placeholders(task_type)
            ok, reasons = validate_llm_sql(fixed_sql, required_placeholders)

            attempt.validation_passed = ok
            attempt.validation_reasons = reasons

            if not ok:
                logger.warning(f"[SQLSelfDebugger] 시도 {attempt_num}: 검증 실패 - {reasons}")
                attempts.append(attempt)
                current_sql = fixed_sql
                current_error = f"Validation failed: {', '.join(reasons)}"
                continue

            # Step 3: Execute SQL
            try:
                results = run_sql_with_forced_params(
                    sql=fixed_sql,
                    params=canonical_params,
                    fetch_all=True,
                    max_rows=100,
                )

                attempt.execution_success = True
                attempts.append(attempt)

                logger.info(f"[SQLSelfDebugger] 성공! 시도 {attempt_num}, 결과 {len(results)}건")

                return DebugResult(
                    success=True,
                    final_sql=fixed_sql,
                    results=results,
                    attempts=attempts,
                    total_attempts=attempt_num,
                )

            except SQLExecutionError as e:
                logger.warning(f"[SQLSelfDebugger] 시도 {attempt_num}: 실행 실패 - {e}")
                attempt.execution_error = str(e)
                attempts.append(attempt)
                current_sql = fixed_sql
                current_error = str(e)
                continue

            except Exception as e:
                logger.error(f"[SQLSelfDebugger] 시도 {attempt_num}: 예외 - {e}")
                attempt.execution_error = str(e)
                attempts.append(attempt)
                break

        # All attempts failed
        logger.warning(f"[SQLSelfDebugger] 모든 시도 실패 ({len(attempts)}회)")
        return DebugResult(
            success=False,
            final_sql=None,
            attempts=attempts,
            total_attempts=len(attempts),
            error=f"All {len(attempts)} attempts failed",
            used_fallback=True,
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton Instance
# ═══════════════════════════════════════════════════════════════════════════════

_debugger: Optional[SQLSelfDebugger] = None


def get_sql_debugger() -> SQLSelfDebugger:
    """SQLSelfDebugger 싱글톤 반환"""
    global _debugger
    if _debugger is None:
        _debugger = SQLSelfDebugger()
    return _debugger

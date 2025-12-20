"""
Execution-based Validation Module

TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 기반 실행 결과 검증:
- SQL 실행 후 결과가 질문 의도와 일치하는지 검증
- 빈 결과, NULL 비율, 값 범위, 결과 형태 검사
- Task 유형별 맞춤 검증 규칙
- 의미적 정합성 검사 (SemanticAlignmentChecker 연동)

Usage:
    from services.execution_validator import get_execution_validator

    validator = get_execution_validator()
    result = validator.validate(
        question="삼성전자 2024-12-20 종가",
        results=[{"stock_name": "삼성전자", "close_price": 56000}],
        task_type="task1",
        expected_columns=["close_price"],
        sql="SELECT close_price FROM v_stock_daily WHERE ..."
    )

    if not result.is_valid:
        print(f"검증 실패: {result.issues}")
"""
import os
import re
from typing import Dict, Any, List, Optional, Set
from dataclasses import dataclass, field
from enum import Enum

import logging

logger = logging.getLogger(__name__)

# Lazy import to avoid circular dependency
_semantic_checker = None

def _get_semantic_checker():
    """SemanticAlignmentChecker lazy import"""
    global _semantic_checker
    if _semantic_checker is None:
        try:
            from graph.semantic_alignment import get_semantic_checker
            _semantic_checker = get_semantic_checker()
        except ImportError:
            logger.warning("[ExecutionValidator] SemanticAlignmentChecker 임포트 실패")
            _semantic_checker = None
    return _semantic_checker


# ═══════════════════════════════════════════════════════════════════════════════
# Configuration
# ═══════════════════════════════════════════════════════════════════════════════

EXECUTION_VALIDATION_ENABLED = os.getenv("EXECUTION_VALIDATION_ENABLED", "1") == "1"
NULL_RATIO_THRESHOLD = float(os.getenv("NULL_RATIO_THRESHOLD", "0.5"))  # 50% 이상 NULL이면 경고


# ═══════════════════════════════════════════════════════════════════════════════
# Data Structures
# ═══════════════════════════════════════════════════════════════════════════════

class ValidationSeverity(str, Enum):
    """검증 이슈 심각도"""
    INFO = "info"           # 정보성 (로그만)
    WARNING = "warning"     # 경고 (서비스 계속, 로그)
    ERROR = "error"         # 오류 (결과 신뢰도 낮음)
    CRITICAL = "critical"   # 치명적 (결과 사용 불가)


@dataclass
class ValidationIssue:
    """검증 이슈"""
    code: str                           # 이슈 코드 (예: "EMPTY_RESULT")
    message: str                        # 사람이 읽을 수 있는 메시지
    severity: ValidationSeverity        # 심각도
    details: Dict[str, Any] = field(default_factory=dict)  # 추가 정보


@dataclass
class ValidationResult:
    """검증 결과"""
    is_valid: bool                      # 검증 통과 여부 (ERROR/CRITICAL 없으면 True)
    issues: List[ValidationIssue] = field(default_factory=list)
    warnings_count: int = 0
    errors_count: int = 0
    checked_rules: List[str] = field(default_factory=list)  # 적용된 규칙 목록

    def add_issue(self, issue: ValidationIssue):
        self.issues.append(issue)
        if issue.severity == ValidationSeverity.WARNING:
            self.warnings_count += 1
        elif issue.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL):
            self.errors_count += 1
            self.is_valid = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "issues": [
                {
                    "code": i.code,
                    "message": i.message,
                    "severity": i.severity.value,
                    "details": i.details,
                }
                for i in self.issues
            ],
            "warnings_count": self.warnings_count,
            "errors_count": self.errors_count,
            "checked_rules": self.checked_rules,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# Task-specific Validation Rules
# ═══════════════════════════════════════════════════════════════════════════════

# Task별 기대 결과 형태
TASK_EXPECTATIONS = {
    "task1": {
        "result_type": "single",        # 단일 결과 기대
        "max_results": 1,
        "required_columns": {"close_price"},
        "optional_columns": {"stock_name", "trade_date", "open_price", "high_price", "low_price", "volume"},
    },
    "task2": {
        "result_type": "list",          # 리스트 결과 기대
        "min_results": 0,
        "max_results": 1000,
        "required_columns": {"stock_name"},
        "optional_columns": {"change_rate", "volume", "close_price", "market"},
    },
    "task3": {
        "result_type": "list",
        "min_results": 0,
        "required_columns": {"stock_name"},
        "optional_columns": {"rsi", "golden_cross", "dead_cross", "trade_date"},
    },
    "task6": {
        "result_type": "comparison",    # 비교 결과
        "min_results": 2,
        "max_results": 2,
        "required_columns": {"stock_name"},
    },
    "task7": {
        "result_type": "single",
        "max_results": 1,
        "required_columns": {"close_value"},
        "optional_columns": {"change_rate", "index_code"},
    },
    "task8": {
        "result_type": "single",
        "max_results": 1,
        "required_columns": set(),      # 서비스 레벨에서 처리
    },
}

# 컬럼별 유효 범위 (금융 도메인 특화)
COLUMN_VALUE_RANGES = {
    "close_price": {"min": 0, "max": 100_000_000},      # 0 ~ 1억원
    "open_price": {"min": 0, "max": 100_000_000},
    "high_price": {"min": 0, "max": 100_000_000},
    "low_price": {"min": 0, "max": 100_000_000},
    "volume": {"min": 0, "max": 10_000_000_000},        # 0 ~ 100억주
    "change_rate": {"min": -30, "max": 30},             # -30% ~ +30% (상하한가)
    "rsi": {"min": 0, "max": 100},                      # RSI 0~100
    "close_value": {"min": 0, "max": 100_000},          # 지수 0~10만
    "market_cap": {"min": 0, "max": 1_000_000_000_000_000},  # 0 ~ 1000조
}

# ═══════════════════════════════════════════════════════════════════════════════
# ExecutionValidator Class
# ═══════════════════════════════════════════════════════════════════════════════

class ExecutionValidator:
    """
    실행 결과 검증기

    TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
    1. 빈 결과셋 검증
    2. 필수 컬럼 존재 확인
    3. NULL 비율 검사
    4. 값 범위 검증 (금융 도메인 특화)
    5. 결과 형태 검증 (단일 vs 리스트)
    6. 질문 의도와 결과 일치성 검사
    """

    def __init__(self, enabled: bool = EXECUTION_VALIDATION_ENABLED):
        self.enabled = enabled

    def validate(
        self,
        question: str,
        results: List[Dict[str, Any]],
        task_type: str,
        expected_columns: Optional[Set[str]] = None,
        sql: Optional[str] = None,
    ) -> ValidationResult:
        """
        실행 결과 검증

        Args:
            question: 원본 사용자 질문
            results: SQL 실행 결과 (List[Dict])
            task_type: Task 유형 ("task1", "task2", etc.)
            expected_columns: 기대 컬럼 집합 (없으면 Task 기본값 사용)
            sql: 실행된 SQL (선택적, 추가 분석용)

        Returns:
            ValidationResult
        """
        validation_result = ValidationResult(is_valid=True)

        if not self.enabled:
            logger.debug("[ExecutionValidator] 비활성화됨")
            return validation_result

        # Task expectations 가져오기
        expectations = TASK_EXPECTATIONS.get(task_type, {})

        # 1. 빈 결과셋 검증
        self._check_empty_results(
            results, question, task_type, expectations, validation_result
        )
        validation_result.checked_rules.append("empty_results")

        # 결과가 있을 때만 추가 검증
        if results:
            # 2. 필수 컬럼 존재 확인
            self._check_required_columns(
                results, expected_columns, expectations, validation_result
            )
            validation_result.checked_rules.append("required_columns")

            # 3. NULL 비율 검사
            self._check_null_ratio(results, validation_result)
            validation_result.checked_rules.append("null_ratio")

            # 4. 값 범위 검증
            self._check_value_ranges(results, validation_result)
            validation_result.checked_rules.append("value_ranges")

            # 5. 결과 형태 검증
            self._check_result_shape(
                results, question, task_type, expectations, validation_result
            )
            validation_result.checked_rules.append("result_shape")

            # 6. 의도 일치성 검사 (기본)
            self._check_intent_match(results, question, task_type, validation_result)
            validation_result.checked_rules.append("intent_match")

            # 7. 의미적 정합성 검사 (SQL 제공 시)
            if sql:
                self._check_semantic_alignment(question, sql, validation_result)
                validation_result.checked_rules.append("semantic_alignment")

        # 로깅
        if validation_result.is_valid:
            logger.info(f"[ExecutionValidator] 검증 통과: {task_type}, {len(results)}건")
        else:
            logger.warning(
                f"[ExecutionValidator] 검증 실패: {task_type}, "
                f"errors={validation_result.errors_count}, "
                f"warnings={validation_result.warnings_count}"
            )

        return validation_result

    def _check_empty_results(
        self,
        results: List[Dict[str, Any]],
        question: str,
        task_type: str,
        expectations: Dict[str, Any],
        validation_result: ValidationResult,
    ):
        """빈 결과셋 검증"""
        if not results:
            # Task2/Task3는 빈 결과가 정상일 수 있음
            if task_type in ("task2", "task3"):
                validation_result.add_issue(ValidationIssue(
                    code="EMPTY_RESULT_LIST",
                    message="조건에 맞는 결과가 없습니다",
                    severity=ValidationSeverity.INFO,
                    details={"task_type": task_type, "question": question[:50]},
                ))
            else:
                # Task1, Task6, Task7 등은 결과 필수
                validation_result.add_issue(ValidationIssue(
                    code="EMPTY_RESULT_REQUIRED",
                    message="결과가 없습니다. WHERE 조건을 확인하세요.",
                    severity=ValidationSeverity.WARNING,
                    details={"task_type": task_type, "question": question[:50]},
                ))

    def _check_required_columns(
        self,
        results: List[Dict[str, Any]],
        expected_columns: Optional[Set[str]],
        expectations: Dict[str, Any],
        validation_result: ValidationResult,
    ):
        """필수 컬럼 존재 확인"""
        if not results:
            return

        # 실제 컬럼
        actual_columns = set(results[0].keys())

        # 기대 컬럼 (명시적 > Task 기본값)
        required = expected_columns or expectations.get("required_columns", set())

        # 누락 컬럼 확인
        missing_columns = required - actual_columns
        if missing_columns:
            validation_result.add_issue(ValidationIssue(
                code="MISSING_COLUMNS",
                message=f"필수 컬럼 누락: {', '.join(missing_columns)}",
                severity=ValidationSeverity.ERROR,
                details={
                    "missing": list(missing_columns),
                    "actual": list(actual_columns),
                },
            ))

    def _check_null_ratio(
        self,
        results: List[Dict[str, Any]],
        validation_result: ValidationResult,
    ):
        """NULL 비율 검사"""
        if not results:
            return

        # 중요 컬럼의 NULL 비율 검사
        important_columns = {"close_price", "stock_name", "change_rate", "volume"}

        for col in important_columns:
            null_count = sum(1 for r in results if r.get(col) is None)
            total = len(results)

            if total > 0:
                null_ratio = null_count / total

                if null_ratio >= NULL_RATIO_THRESHOLD:
                    validation_result.add_issue(ValidationIssue(
                        code="HIGH_NULL_RATIO",
                        message=f"컬럼 '{col}'의 NULL 비율이 높습니다: {null_ratio:.1%}",
                        severity=ValidationSeverity.WARNING,
                        details={
                            "column": col,
                            "null_count": null_count,
                            "total": total,
                            "ratio": null_ratio,
                        },
                    ))

    def _check_value_ranges(
        self,
        results: List[Dict[str, Any]],
        validation_result: ValidationResult,
    ):
        """값 범위 검증 (금융 도메인 특화)"""
        if not results:
            return

        for col, ranges in COLUMN_VALUE_RANGES.items():
            min_val = ranges["min"]
            max_val = ranges["max"]

            for i, row in enumerate(results):
                value = row.get(col)
                if value is None:
                    continue

                try:
                    num_value = float(value)

                    if num_value < min_val or num_value > max_val:
                        validation_result.add_issue(ValidationIssue(
                            code="VALUE_OUT_OF_RANGE",
                            message=f"컬럼 '{col}'의 값이 범위를 벗어남: {num_value}",
                            severity=ValidationSeverity.WARNING,
                            details={
                                "column": col,
                                "value": num_value,
                                "expected_range": [min_val, max_val],
                                "row_index": i,
                            },
                        ))
                        break  # 컬럼당 1개 이슈만

                except (ValueError, TypeError):
                    pass  # 숫자 변환 불가 컬럼은 스킵

    def _check_result_shape(
        self,
        results: List[Dict[str, Any]],
        question: str,
        task_type: str,
        expectations: Dict[str, Any],
        validation_result: ValidationResult,
    ):
        """결과 형태 검증 (단일 vs 리스트)"""
        result_count = len(results)
        expected_type = expectations.get("result_type", "list")

        # 단일 결과 기대인데 여러 개 반환
        if expected_type == "single":
            max_results = expectations.get("max_results", 1)
            if result_count > max_results:
                validation_result.add_issue(ValidationIssue(
                    code="TOO_MANY_RESULTS",
                    message=f"단일 결과 기대인데 {result_count}개 반환됨",
                    severity=ValidationSeverity.WARNING,
                    details={
                        "expected": max_results,
                        "actual": result_count,
                        "task_type": task_type,
                    },
                ))

        # 비교 결과인데 2개가 아닌 경우
        elif expected_type == "comparison":
            min_results = expectations.get("min_results", 2)
            max_results = expectations.get("max_results", 2)
            if result_count < min_results or result_count > max_results:
                validation_result.add_issue(ValidationIssue(
                    code="COMPARISON_RESULT_COUNT",
                    message=f"비교 결과는 2개 기대, 실제: {result_count}개",
                    severity=ValidationSeverity.WARNING,
                    details={
                        "expected": [min_results, max_results],
                        "actual": result_count,
                    },
                ))

    def _check_intent_match(
        self,
        results: List[Dict[str, Any]],
        question: str,
        task_type: str,
        validation_result: ValidationResult,
    ):
        """질문 의도와 결과 일치성 검사"""
        question_lower = question.lower()

        # 집계 의도인데 집계 결과가 아닌 경우
        agg_keywords = ["평균", "합계", "총", "몇 개", "몇 번", "횟수"]
        has_agg_intent = any(kw in question for kw in agg_keywords)

        if has_agg_intent and len(results) > 1:
            # 집계 결과는 보통 1행
            # 하지만 GROUP BY 결과일 수 있으므로 WARNING만
            validation_result.add_issue(ValidationIssue(
                code="AGGREGATION_INTENT_MISMATCH",
                message="집계 의도인데 여러 행이 반환됨 (GROUP BY 확인 필요)",
                severity=ValidationSeverity.INFO,
                details={
                    "result_count": len(results),
                    "question_snippet": question[:30],
                },
            ))

        # "상위 N개" 의도 확인
        top_n_match = re.search(r'(?:상위|탑|top|하위|bottom)\s*(\d+)', question_lower)
        if top_n_match:
            expected_n = int(top_n_match.group(1))
            if len(results) > expected_n:
                validation_result.add_issue(ValidationIssue(
                    code="TOP_N_EXCEEDED",
                    message=f"상위 {expected_n}개 기대, 실제 {len(results)}개 반환",
                    severity=ValidationSeverity.WARNING,
                    details={
                        "expected_n": expected_n,
                        "actual": len(results),
                    },
                ))

    def _check_semantic_alignment(
        self,
        question: str,
        sql: str,
        validation_result: ValidationResult,
    ):
        """
        의미적 정합성 검사 (SemanticAlignmentChecker 연동)

        질문 의도와 SQL 의도 일치 여부 검증
        """
        checker = _get_semantic_checker()

        if checker is None or not checker.is_enabled():
            logger.debug("[ExecutionValidator] SemanticAlignmentChecker 비활성화")
            return

        try:
            alignment_result = checker.check_alignment(question, sql)

            # 불일치 이슈 추가
            for issue_msg in alignment_result.issues:
                validation_result.add_issue(ValidationIssue(
                    code="SEMANTIC_ALIGNMENT_ERROR",
                    message=issue_msg,
                    severity=ValidationSeverity.ERROR,
                    details={
                        "alignment_score": alignment_result.alignment_score,
                        "question_intent": (
                            alignment_result.question_intent.primary_intent.value
                            if alignment_result.question_intent else None
                        ),
                        "sql_intent": (
                            alignment_result.sql_intent.primary_intent.value
                            if alignment_result.sql_intent else None
                        ),
                    },
                ))

            # 경고 추가
            for warning_msg in alignment_result.warnings:
                validation_result.add_issue(ValidationIssue(
                    code="SEMANTIC_ALIGNMENT_WARNING",
                    message=warning_msg,
                    severity=ValidationSeverity.WARNING,
                    details={
                        "alignment_score": alignment_result.alignment_score,
                    },
                ))

            # 점수가 낮으면 경고
            if alignment_result.alignment_score < 0.3 and not alignment_result.issues:
                validation_result.add_issue(ValidationIssue(
                    code="LOW_ALIGNMENT_SCORE",
                    message=f"의미적 정합성 점수 낮음: {alignment_result.alignment_score:.2f}",
                    severity=ValidationSeverity.WARNING,
                    details={
                        "alignment_score": alignment_result.alignment_score,
                        "threshold": 0.3,
                    },
                ))

        except Exception as e:
            logger.warning(f"[ExecutionValidator] 의미적 정합성 검사 오류: {e}")
            # 검사 실패해도 전체 검증은 계속

    def validate_semantic_alignment(
        self,
        question: str,
        results: List[Dict[str, Any]],
        sql: str,
    ) -> ValidationResult:
        """
        의미적 정합성 검사 (고급)

        SQL 실행 결과가 질문의 의미와 일치하는지 확인
        - 질문에서 언급된 종목이 결과에 있는지
        - 질문에서 언급된 날짜가 결과에 있는지
        """
        validation_result = ValidationResult(is_valid=True)

        if not results:
            return validation_result

        # 질문에서 종목명 추출 시도 (간단한 패턴)
        # 실제로는 FinalCompanyExtractor 사용 권장
        stock_pattern = r'(삼성전자|SK하이닉스|LG전자|현대차|카카오|네이버|셀트리온)'
        mentioned_stocks = set(re.findall(stock_pattern, question))

        if mentioned_stocks:
            result_stocks = set()
            for r in results:
                stock_name = r.get("stock_name") or r.get("company") or ""
                if stock_name:
                    result_stocks.add(stock_name)

            missing_stocks = mentioned_stocks - result_stocks
            if missing_stocks and len(results) < 10:  # 리스트 쿼리는 스킵
                validation_result.add_issue(ValidationIssue(
                    code="MENTIONED_STOCK_MISSING",
                    message=f"질문에서 언급된 종목이 결과에 없음: {', '.join(missing_stocks)}",
                    severity=ValidationSeverity.WARNING,
                    details={
                        "mentioned": list(mentioned_stocks),
                        "in_results": list(result_stocks),
                    },
                ))

        return validation_result


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton Instance
# ═══════════════════════════════════════════════════════════════════════════════

_validator: Optional[ExecutionValidator] = None


def get_execution_validator() -> ExecutionValidator:
    """ExecutionValidator 싱글톤 반환"""
    global _validator
    if _validator is None:
        _validator = ExecutionValidator()
    return _validator


def reload_execution_validator() -> ExecutionValidator:
    """ExecutionValidator 리로드 (테스트용)"""
    global _validator
    _validator = ExecutionValidator()
    return _validator

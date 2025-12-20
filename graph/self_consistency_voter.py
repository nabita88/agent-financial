"""
Self-Consistency Voter Module

TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 기반 Self-Consistency 구현:
- 다중 SQL 후보 생성 (높은 temperature)
- 실행 결과로 그룹화
- 가장 일관된 결과 투표로 선택
- 승리 그룹에서 가장 짧은 SQL 반환 (단순성 휴리스틱)

Usage:
    from graph.self_consistency_voter import get_self_consistency_voter

    voter = get_self_consistency_voter()
    result = voter.vote(
        question="삼성전자 2024-12-20 종가",
        task_type="task1",
        canonical_params={"stock_name": "삼성전자", "trade_date": "2024-12-20"}
    )

    if result.success:
        print(f"선택된 SQL: {result.selected_sql}")
        print(f"실행 결과: {result.results}")
"""
import os
import json
import hashlib
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field
from collections import defaultdict
from .openai_compat import OpenAI, create_openai_client

from services.sql_guard import (
    validate_llm_sql,
    run_sql_with_forced_params,
    get_required_placeholders,
    SQLExecutionError,
)

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# Configuration
# ═══════════════════════════════════════════════════════════════════════════════

SELF_CONSISTENCY_ENABLED = os.getenv("SELF_CONSISTENCY_ENABLED", "0") == "1"
SELF_CONSISTENCY_N_CANDIDATES = int(os.getenv("SELF_CONSISTENCY_N_CANDIDATES", "8"))
SELF_CONSISTENCY_TEMPERATURE = float(os.getenv("SELF_CONSISTENCY_TEMPERATURE", "0.8"))
SELF_CONSISTENCY_MODEL = os.getenv("SELF_CONSISTENCY_MODEL", "gpt-4o-mini")
SELF_CONSISTENCY_MIN_AGREEMENT = int(os.getenv("SELF_CONSISTENCY_MIN_AGREEMENT", "2"))


# ═══════════════════════════════════════════════════════════════════════════════
# Prompts
# ═══════════════════════════════════════════════════════════════════════════════

SQL_GENERATION_SYSTEM_PROMPT = """You are a SQL expert for Korean stock market database.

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
Return ONLY the SQL query, no explanation.
"""

SQL_GENERATION_USER_PROMPT = """Generate a SQL query for this question:

Question: {question}
Task Type: {task_type}

Available Parameters: {params}

Return ONLY the SQL query using the placeholders above.
"""


# ═══════════════════════════════════════════════════════════════════════════════
# Data Structures
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class SQLCandidate:
    """Single SQL candidate"""
    sql: str
    valid: bool
    validation_reasons: List[str] = field(default_factory=list)
    execution_success: bool = False
    execution_error: Optional[str] = None
    results: List[Dict[str, Any]] = field(default_factory=list)
    result_hash: Optional[str] = None


@dataclass
class VoteResult:
    """Self-consistency voting result"""
    success: bool
    selected_sql: Optional[str] = None
    results: List[Dict[str, Any]] = field(default_factory=list)
    total_candidates: int = 0
    valid_candidates: int = 0
    executed_candidates: int = 0
    winning_group_size: int = 0
    agreement_ratio: float = 0.0
    all_groups: Dict[str, int] = field(default_factory=dict)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "selected_sql": self.selected_sql[:100] + "..." if self.selected_sql and len(self.selected_sql) > 100 else self.selected_sql,
            "results_count": len(self.results),
            "total_candidates": self.total_candidates,
            "valid_candidates": self.valid_candidates,
            "executed_candidates": self.executed_candidates,
            "winning_group_size": self.winning_group_size,
            "agreement_ratio": round(self.agreement_ratio, 2),
            "error": self.error,
        }


# ═══════════════════════════════════════════════════════════════════════════════
# SelfConsistencyVoter Class
# ═══════════════════════════════════════════════════════════════════════════════

class SelfConsistencyVoter:
    """
    Self-Consistency 투표 기반 SQL 선택기

    TEXT_TO_SQL_WRITER_CHECKER_GUIDE.md 구현:
    1. 다양한 SQL 후보 생성 (높은 temperature)
    2. 각 후보 검증 (1선 방어)
    3. 유효한 후보들 실행
    4. 실행 결과로 그룹화 (결과 해시)
    5. 가장 큰 그룹 선택 (가장 일관된 결과)
    6. 승리 그룹에서 가장 짧은 SQL 반환 (단순성 휴리스틱)

    설정:
        SELF_CONSISTENCY_ENABLED: 활성화 (기본 False)
        SELF_CONSISTENCY_N_CANDIDATES: 후보 개수 (기본 8)
        SELF_CONSISTENCY_TEMPERATURE: 생성 temperature (기본 0.8)
        SELF_CONSISTENCY_MIN_AGREEMENT: 최소 동의 개수 (기본 2)
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = SELF_CONSISTENCY_MODEL,
        n_candidates: int = SELF_CONSISTENCY_N_CANDIDATES,
        temperature: float = SELF_CONSISTENCY_TEMPERATURE,
        min_agreement: int = SELF_CONSISTENCY_MIN_AGREEMENT,
        enabled: bool = SELF_CONSISTENCY_ENABLED,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self.n_candidates = n_candidates
        self.temperature = temperature
        self.min_agreement = min_agreement
        self.enabled = enabled
        self._client: Optional[OpenAI] = None

        if not self.api_key:
            logger.warning("[SelfConsistencyVoter] OpenAI API 키 없음 - 비활성화됨")
            self.enabled = False

    @property
    def client(self) -> Optional[OpenAI]:
        """Lazy initialization"""
        if self._client is None and self.api_key:
            self._client = create_openai_client(self.api_key, log=logger)
        return self._client

    def is_enabled(self) -> bool:
        """Self-consistency 활성화 여부"""
        return self.enabled and self.client is not None

    def _generate_sql_candidate(
        self,
        question: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> Optional[str]:
        """
        단일 SQL 후보 생성 (높은 temperature)
        """
        if not self.client:
            return None

        params_str = json.dumps(canonical_params, ensure_ascii=False, indent=2)

        prompt = SQL_GENERATION_USER_PROMPT.format(
            question=question,
            task_type=task_type,
            params=params_str,
        )

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SQL_GENERATION_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=500,
                temperature=self.temperature,
            )

            sql = response.choices[0].message.content.strip()

            # Clean up markdown code blocks if present
            if sql.startswith("```"):
                lines = sql.split("\n")
                sql = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])

            return sql.strip()

        except Exception as e:
            logger.warning(f"[SelfConsistencyVoter] SQL 생성 오류: {e}")
            return None

    def _hash_results(self, results: List[Dict[str, Any]]) -> str:
        """
        실행 결과를 해시로 변환 (그룹화용)

        결과 순서와 무관하게 동일한 데이터면 동일한 해시
        """
        if not results:
            return "empty"

        try:
            # 결과를 정렬 가능한 형태로 변환
            normalized = []
            for row in results:
                # 각 행을 정렬된 튜플로 변환
                sorted_items = sorted(
                    [(k, str(v)) for k, v in row.items()],
                    key=lambda x: x[0]
                )
                normalized.append(tuple(sorted_items))

            # 전체 결과를 정렬하여 해시
            normalized.sort()
            hash_input = json.dumps(normalized, ensure_ascii=False)
            return hashlib.md5(hash_input.encode()).hexdigest()[:16]

        except Exception as e:
            logger.warning(f"[SelfConsistencyVoter] 해시 생성 오류: {e}")
            return f"error_{id(results)}"

    def _validate_and_execute(
        self,
        sql: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> SQLCandidate:
        """
        SQL 검증 및 실행
        """
        candidate = SQLCandidate(sql=sql, valid=False)

        # 1. 1선 방어 검증
        required_placeholders = get_required_placeholders(task_type)
        ok, reasons = validate_llm_sql(sql, required_placeholders)

        candidate.validation_reasons = reasons

        if not ok:
            logger.debug(f"[SelfConsistencyVoter] 검증 실패: {reasons}")
            return candidate

        candidate.valid = True

        # 2. SQL 실행
        try:
            results = run_sql_with_forced_params(
                sql=sql,
                params=canonical_params,
                fetch_all=True,
                max_rows=100,
            )

            candidate.execution_success = True
            candidate.results = results
            candidate.result_hash = self._hash_results(results)

            logger.debug(f"[SelfConsistencyVoter] 실행 성공: {len(results)}건, hash={candidate.result_hash}")

        except SQLExecutionError as e:
            candidate.execution_error = str(e)
            logger.debug(f"[SelfConsistencyVoter] 실행 오류: {e}")

        except Exception as e:
            candidate.execution_error = str(e)
            logger.warning(f"[SelfConsistencyVoter] 예외: {e}")

        return candidate

    def vote(
        self,
        question: str,
        task_type: str,
        canonical_params: Dict[str, Any],
    ) -> VoteResult:
        """
        Self-Consistency 투표 메인 함수

        Flow:
        1. n_candidates개 SQL 후보 생성
        2. 각 후보 검증 및 실행
        3. 실행 결과로 그룹화
        4. 가장 큰 그룹 선택
        5. 승리 그룹에서 가장 짧은 SQL 반환

        Args:
            question: 원본 사용자 질문
            task_type: Task 유형 ("task1", "task2", etc.)
            canonical_params: 실행 시 사용할 파라미터

        Returns:
            VoteResult
        """
        # 비활성화 시 실패 반환
        if not self.is_enabled():
            logger.info("[SelfConsistencyVoter] 비활성화됨")
            return VoteResult(
                success=False,
                error="Self-consistency disabled",
            )

        logger.info(f"[SelfConsistencyVoter] 투표 시작: n={self.n_candidates}, T={self.temperature}")

        candidates: List[SQLCandidate] = []
        execution_groups: Dict[str, List[SQLCandidate]] = defaultdict(list)

        # 1. 다중 SQL 후보 생성 및 실행
        for i in range(self.n_candidates):
            sql = self._generate_sql_candidate(question, task_type, canonical_params)

            if not sql:
                continue

            # 중복 SQL 스킵
            if any(c.sql == sql for c in candidates):
                logger.debug(f"[SelfConsistencyVoter] 후보 {i+1}: 중복 스킵")
                continue

            candidate = self._validate_and_execute(sql, task_type, canonical_params)
            candidates.append(candidate)

            # 실행 성공 시 그룹화
            if candidate.execution_success and candidate.result_hash:
                execution_groups[candidate.result_hash].append(candidate)

            logger.debug(
                f"[SelfConsistencyVoter] 후보 {i+1}: "
                f"valid={candidate.valid}, exec={candidate.execution_success}"
            )

        # 통계 계산
        total = len(candidates)
        valid_count = sum(1 for c in candidates if c.valid)
        executed_count = sum(1 for c in candidates if c.execution_success)

        logger.info(
            f"[SelfConsistencyVoter] 후보 현황: "
            f"total={total}, valid={valid_count}, executed={executed_count}"
        )

        # 2. 실행 성공한 후보가 없으면 실패
        if not execution_groups:
            logger.warning("[SelfConsistencyVoter] 실행 성공한 후보 없음")
            return VoteResult(
                success=False,
                total_candidates=total,
                valid_candidates=valid_count,
                executed_candidates=executed_count,
                error="No successfully executed candidates",
            )

        # 3. 가장 큰 그룹 찾기 (투표)
        largest_group_hash = max(execution_groups.keys(), key=lambda h: len(execution_groups[h]))
        largest_group = execution_groups[largest_group_hash]
        winning_size = len(largest_group)

        # 그룹 크기 정보
        all_groups = {h: len(g) for h, g in execution_groups.items()}

        logger.info(
            f"[SelfConsistencyVoter] 투표 결과: "
            f"winning_size={winning_size}, groups={len(execution_groups)}"
        )

        # 4. 최소 동의 조건 확인
        if winning_size < self.min_agreement:
            logger.warning(
                f"[SelfConsistencyVoter] 최소 동의 미충족: "
                f"{winning_size} < {self.min_agreement}"
            )
            return VoteResult(
                success=False,
                total_candidates=total,
                valid_candidates=valid_count,
                executed_candidates=executed_count,
                winning_group_size=winning_size,
                agreement_ratio=winning_size / executed_count if executed_count > 0 else 0,
                all_groups=all_groups,
                error=f"Minimum agreement not met: {winning_size} < {self.min_agreement}",
            )

        # 5. 승리 그룹에서 가장 짧은 SQL 선택 (단순성 휴리스틱)
        selected_candidate = min(largest_group, key=lambda c: len(c.sql))

        agreement_ratio = winning_size / executed_count if executed_count > 0 else 0

        logger.info(
            f"[SelfConsistencyVoter] 선택 완료: "
            f"agreement={agreement_ratio:.1%}, results={len(selected_candidate.results)}건"
        )

        return VoteResult(
            success=True,
            selected_sql=selected_candidate.sql,
            results=selected_candidate.results,
            total_candidates=total,
            valid_candidates=valid_count,
            executed_candidates=executed_count,
            winning_group_size=winning_size,
            agreement_ratio=agreement_ratio,
            all_groups=all_groups,
        )


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton Instance
# ═══════════════════════════════════════════════════════════════════════════════

_voter: Optional[SelfConsistencyVoter] = None


def get_self_consistency_voter() -> SelfConsistencyVoter:
    """SelfConsistencyVoter 싱글톤 반환"""
    global _voter
    if _voter is None:
        _voter = SelfConsistencyVoter()
    return _voter

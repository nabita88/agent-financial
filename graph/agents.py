"""
Hybrid Multi-Agent Module

architecture.md 기반 구현:
- HybridWriterAgent: 규칙 우선 → LLM 폴백 쿼리 생성
- HybridCheckerAgent: 규칙 우선 → LLM 폴백 검증
- AgentOrchestrator: Writer/Checker 조율

Updated: 2024-12 - Added rewrite guardrail for token repetition detection
Updated: 2024-12 - 1선 방어 리팩터링: LLM은 부가 조건 JSON만 반환
  - extract_conditions(): LLM → JSON 조건만 추출
  - sanitize_conditions(): 금지 키 제거 + 화이트리스트 검증
"""
from typing import Dict, Any, Optional, Tuple, List, Set
from dataclasses import dataclass, field
from abc import ABC, abstractmethod
from enum import Enum
import time
import uuid
import re
import json
import os

from .config import get_config
from .metrics import get_metrics_collector
from .drift_detector import DriftDetector, ImportantTokens
from .logging_config import query_fingerprint, setup_agent_logger
from .patterns import SYNONYMS, classify_query_type
from lastsa.company_extractor import FinalCompanyExtractor
from .company_resolver import get_company_extractor

logger = setup_agent_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# 1선 방어: LLM 부가 조건 JSON 추출 (Parameter Injection 리팩터링)
# ═══════════════════════════════════════════════════════════════════════════════

CONDITION_PROMPT = '''사용자 쿼리를 분석하여 다음 JSON 형식으로만 반환해라:
{
  "columns": ["close_price"],
  "filters": [],
  "market_filter": null,
  "sort_by": null,
  "sort_order": "desc",
  "limit": null
}

규칙:
1. columns: 사용자가 원하는 데이터 컬럼 (기본: ["close_price"])
   - 허용 값: open_price, high_price, low_price, close_price, volume, volume_ratio, change_rate, rsi, ma5, ma20, ma60, bollinger_upper, bollinger_middle, bollinger_lower, market_cap, sector

2. filters: 조건 필터 배열 (기본: [])
   - 형식: [{"column": "컬럼명", "operator": ">=", "value": 숫자}]
   - 허용 operator: >=, >, <=, <, =, !=
   - 예시:
     - "거래량 30배 초과" → [{"column": "volume_ratio", "operator": ">=", "value": 30}]
     - "상승률 5% 이상" → [{"column": "change_rate", "operator": ">=", "value": 5}]
     - "RSI 30 이하" → [{"column": "rsi", "operator": "<=", "value": 30}]

3. market_filter: 시장 필터 (null 또는 "KOSPI" 또는 "KOSDAQ")
4. sort_by: 정렬 기준 컬럼 (null 또는 허용 컬럼명)
5. sort_order: 정렬 방향 ("asc" 또는 "desc")
6. limit: 결과 개수 제한 (null 또는 정수)

금지 규칙 (절대 포함하지 마라):
- trade_date, start_date, end_date, date 등 날짜 관련 키/값
- stock_name, stock_code 등 종목 관련 키/값
- YYYY-MM-DD 형식의 날짜 문자열

JSON 외 텍스트를 절대 출력하지 마라.
'''

# 허용된 컬럼 화이트리스트
ALLOWED_COLUMNS: Set[str] = {
    "open_price", "high_price", "low_price", "close_price",
    "volume", "volume_ratio", "prev_volume_ratio",
    "change_rate", "rsi",
    "ma5", "ma20", "ma60",
    "bollinger_upper", "bollinger_middle", "bollinger_lower",
    "market_cap", "sector", "market",
    "stock_name", "stock_code",
}

# 허용된 정렬 컬럼
ALLOWED_SORT_COLUMNS: Set[str] = {
    "close_price", "open_price", "high_price", "low_price",
    "volume", "change_rate", "rsi", "market_cap",
}

# 허용된 시장 필터 값
ALLOWED_MARKET_FILTERS: Set[str] = {"KOSPI", "KOSDAQ"}

# 금지된 키 (LLM 응답에서 무조건 제거)
FORBIDDEN_KEYS: Set[str] = {
    "trade_date", "start_date", "end_date", "date",
    "stock_name", "stock_code", "stock_names", "stock_codes",
    "기간", "날짜", "종목", "종목명", "종목코드",
}

# 기본 조건 값
DEFAULT_CONDITIONS: Dict[str, Any] = {
    "columns": ["close_price"],
    "market_filter": None,
    "sort_by": None,
    "sort_order": "desc",
    "limit": None,
}


def sanitize_conditions(conditions: Dict[str, Any]) -> Dict[str, Any]:
    """
    [1선 방어] LLM 반환 조건을 안전하게 정제

    1. 금지 키 제거 (날짜/종목 관련)
    2. columns 화이트리스트 검증
    3. market_filter 화이트리스트 검증
    4. sort_by 화이트리스트 검증
    5. 날짜/종목코드 패턴 값 제거

    Returns:
        정제된 conditions dict (금지 값 모두 제거됨)
    """
    if not isinstance(conditions, dict):
        return DEFAULT_CONDITIONS.copy()

    result = DEFAULT_CONDITIONS.copy()

    # 1. 금지 키 제거
    for key in list(conditions.keys()):
        if key.lower() in FORBIDDEN_KEYS or any(
            forbidden in key.lower() for forbidden in ["date", "stock", "종목", "날짜", "기간"]
        ):
            logger.debug(f"[sanitize_conditions] 금지 키 제거: {key}")
            continue

        # 2. 값에서 날짜/종목코드 패턴 감지 및 제거
        value = conditions[key]
        if isinstance(value, str):
            # 날짜 패턴: YYYY-MM-DD, YYYY.MM.DD, YYYY/MM/DD
            if re.search(r'\d{4}[-./]\d{2}[-./]\d{2}', value):
                logger.debug(f"[sanitize_conditions] 날짜 값 무시: {key}={value}")
                continue
            # 종목코드 패턴: 6자리 숫자
            if re.match(r'^\d{6}$', value):
                logger.debug(f"[sanitize_conditions] 종목코드 값 무시: {key}={value}")
                continue

    # 3. columns 화이트리스트 검증
    if "columns" in conditions:
        raw_columns = conditions["columns"]
        if isinstance(raw_columns, list):
            valid_columns = [c for c in raw_columns if c in ALLOWED_COLUMNS]
            if valid_columns:
                result["columns"] = valid_columns

    # 4. market_filter 화이트리스트 검증
    if "market_filter" in conditions:
        mf = conditions["market_filter"]
        if mf is None or (isinstance(mf, str) and mf.upper() in ALLOWED_MARKET_FILTERS):
            result["market_filter"] = mf.upper() if mf else None

    # 5. sort_by 화이트리스트 검증
    if "sort_by" in conditions:
        sb = conditions["sort_by"]
        if sb is None or (isinstance(sb, str) and sb in ALLOWED_SORT_COLUMNS):
            result["sort_by"] = sb

    # 6. sort_order 검증
    if "sort_order" in conditions:
        so = conditions["sort_order"]
        if isinstance(so, str) and so.lower() in ("asc", "desc"):
            result["sort_order"] = so.lower()

    # 7. limit 검증
    if "limit" in conditions:
        lim = conditions["limit"]
        if lim is None or (isinstance(lim, int) and 0 < lim <= 1000):
            result["limit"] = lim

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# Rewrite Guardrail: Token Repetition Detection & Stock Name Protection
# ═══════════════════════════════════════════════════════════════════════════════

class RewriteGuardrail:
    """
    Writer 출력 검증 guardrail

    목적:
    - LLM이 생성한 rewrite가 토큰 반복(예: 'SK텔레콤레콤레콤')을 포함하면 무효화
    - 종목명이 손상되면 무효화
    - original_query로 폴백

    사용법:
        guardrail = RewriteGuardrail()
        is_valid, reason = guardrail.validate_rewrite(original, rewritten, stock_names)
    """

    # 길이 급증 임계값 (original 대비)
    LENGTH_INCREASE_THRESHOLD = 1.5

    def detect_ngram_repetition(self, text: str, min_n: int = 2, max_n: int = 5) -> Optional[str]:
        """
        n-gram 반복 패턴 감지

        Args:
            text: 검사할 텍스트
            min_n: 최소 n-gram 길이
            max_n: 최대 n-gram 길이

        Returns:
            반복된 n-gram 문자열 (없으면 None)

        Examples:
            "SK텔레콤레콤레콤" -> "레콤" (2-gram 반복)
            "삼성전자전자전자" -> "전자" (2-gram 반복)
        """
        for n in range(min_n, max_n + 1):
            # n-gram이 연속 2회 이상 반복되는 패턴
            # 예: (.{2,5})\1+ -> 2~5글자가 1회 이상 반복
            pattern = rf'(.{{{n}}})\1+'
            match = re.search(pattern, text)
            if match:
                repeated = match.group(1)
                # 공백이나 일반적인 조사는 무시
                if repeated.strip() and repeated not in ['이', '가', '을', '를', '의', '에', '도', '는', '은']:
                    return repeated
        return None

    def check_stock_name_integrity(
        self,
        original: str,
        rewritten: str,
        stock_names: List[str]
    ) -> Tuple[bool, Optional[str]]:
        """
        종목명 무결성 검사

        Args:
            original: 원본 쿼리
            rewritten: 재작성된 쿼리
            stock_names: 원본에서 추출된 종목명 리스트

        Returns:
            (무결성 유지 여부, 손상된 종목명)
        """
        for stock_name in stock_names:
            if stock_name in original:
                # 1. 종목명이 변형된 패턴 체크
                # 예: "SK텔레콤" -> "SK텔레콤레콤레콤" (뒷부분 반복)
                for i in range(1, len(stock_name)):
                    partial = stock_name[i:]  # 뒷부분
                    if len(partial) >= 2:
                        # 종목명 + 뒷부분 반복 패턴
                        corrupted_pattern = stock_name + partial
                        if corrupted_pattern in rewritten:
                            return False, stock_name

                # 2. 종목명이 아예 없는 경우
                if stock_name not in rewritten:
                    return False, stock_name

        return True, None

    def validate_rewrite(
        self,
        original: str,
        rewritten: str,
        stock_names: Optional[List[str]] = None
    ) -> Tuple[bool, str]:
        """
        rewrite 결과 검증

        Args:
            original: 원본 쿼리
            rewritten: 재작성된 쿼리
            stock_names: 종목명 리스트 (없으면 빈 리스트)

        Returns:
            (유효 여부, 사유)
        """
        stock_names = stock_names or []

        # 1. 동일 쿼리면 OK
        if original.strip() == rewritten.strip():
            return True, "identical"

        # 2. n-gram 반복 감지
        repeated = self.detect_ngram_repetition(rewritten)
        if repeated:
            logger.warning(f"[Guardrail] n-gram 반복 감지: '{repeated}' in '{rewritten}'")
            return False, f"ngram_repetition:{repeated}"

        # 3. 길이 급증 + 반복 패턴 (복합 조건)
        if len(rewritten) > len(original) * self.LENGTH_INCREASE_THRESHOLD:
            # 길이가 급증했으면 반복 패턴이 있을 가능성 높음
            # 더 짧은 n-gram도 체크
            short_repeated = self.detect_ngram_repetition(rewritten, min_n=2, max_n=3)
            if short_repeated:
                logger.warning(f"[Guardrail] 길이 급증 + 반복: len={len(rewritten)} vs {len(original)}")
                return False, f"length_increase_with_repetition:{short_repeated}"

        # 4. 종목명 무결성 검사
        if stock_names:
            is_intact, corrupted = self.check_stock_name_integrity(original, rewritten, stock_names)
            if not is_intact:
                logger.warning(f"[Guardrail] 종목명 손상: '{corrupted}'")
                return False, f"stock_name_corrupted:{corrupted}"

        return True, "valid"


class ProtectedSpanRewriter:
    """
    종목명 보호 rewriter

    Flow:
    1. 종목명을 placeholder로 치환 (예: "SK텔레콤" -> "__STOCK_0__")
    2. LLM rewrite 실행
    3. placeholder를 원래 문자열로 복구
    4. placeholder가 손상되면 원본 반환
    """

    PLACEHOLDER_PREFIX = "__STOCK_"
    PLACEHOLDER_SUFFIX = "__"

    def protect_stock_names(
        self,
        query: str,
        stock_names: List[str]
    ) -> Tuple[str, Dict[str, str]]:
        """
        종목명을 placeholder로 치환

        Args:
            query: 원본 쿼리
            stock_names: 보호할 종목명 리스트

        Returns:
            (치환된 쿼리, placeholder -> 원본 매핑)
        """
        protected = query
        mapping = {}

        for i, stock_name in enumerate(stock_names):
            if stock_name in protected:
                placeholder = f"{self.PLACEHOLDER_PREFIX}{i}{self.PLACEHOLDER_SUFFIX}"
                protected = protected.replace(stock_name, placeholder)
                mapping[placeholder] = stock_name

        return protected, mapping

    def restore_stock_names(
        self,
        rewritten: str,
        mapping: Dict[str, str]
    ) -> Tuple[str, bool]:
        """
        placeholder를 원래 종목명으로 복구

        Args:
            rewritten: rewrite된 쿼리
            mapping: placeholder -> 원본 매핑

        Returns:
            (복구된 쿼리, 모든 placeholder 복구 성공 여부)
        """
        restored = rewritten
        all_restored = True

        for placeholder, original in mapping.items():
            if placeholder in restored:
                restored = restored.replace(placeholder, original)
            else:
                # placeholder가 손상됨
                logger.warning(f"[ProtectedSpan] placeholder 손상: '{placeholder}' not in '{rewritten}'")
                all_restored = False

        return restored, all_restored


class CheckerJudgement(str, Enum):
    """Checker 에이전트 판정 결과"""
    OK = "OK"
    NOT_OK = "NOT_OK"


@dataclass
class WriterOutput:
    """Writer 에이전트 출력 (architecture.md 명세)

    Updated: 2024-12 - 1선 방어 리팩터링
    - conditions: LLM이 반환한 부가 조건 JSON (sanitized)
    """
    primary_query: str
    expanded_query: str
    query_type: str
    method: str  # "rule_based" | "llm_enhanced" | "conditions_only"
    extracted_tokens: Optional[ImportantTokens] = None
    extracted_companies: List[str] = field(default_factory=list)
    company_details: Dict[str, Any] = field(default_factory=dict)
    # [1선 방어] LLM 부가 조건 (sanitized)
    conditions: Dict[str, Any] = field(default_factory=lambda: DEFAULT_CONDITIONS.copy())


@dataclass
class CheckerOutput:
    """Checker 에이전트 출력"""
    judgement: CheckerJudgement
    reasons: List[str] = field(default_factory=list)
    fixed_query: Optional[str] = None
    missing_tokens: Optional[ImportantTokens] = None


class BaseAgent(ABC):
    """에이전트 기본 클래스"""

    @abstractmethod
    def execute(self, state: Dict[str, Any]) -> Dict[str, Any]:
        pass


class HybridWriterAgent(BaseAgent):
    """
    Hybrid Writer 에이전트 (architecture.md 명세)

    1. 규칙 기반 먼저 (비용 0, ~50ms)
       - 쿼리 타입 분류 (info/condition/navigation/concept)
       - 토큰 추출 (날짜, 숫자, 종목명)
       - 동의어 확장

    2. confidence < threshold면 LLM 호출 (~500ms)
       - 의미적 쿼리 재작성
       - 검색 키워드 추가

    3. Guardrail (2024-12 추가)
       - LLM rewrite 후 토큰 반복 감지
       - 종목명 손상 감지
       - 실패 시 원본 유지
    """

    EXPANSION_STRATEGIES = {
        "info": {"expand_synonyms": True, "preserve_strict": False},
        "navigation": {"expand_synonyms": False, "preserve_strict": True},
        "concept": {"expand_synonyms": True, "preserve_strict": True},
        "condition": {"expand_synonyms": False, "preserve_strict": True},
    }

    def __init__(self):
        self._drift_detector: Optional[DriftDetector] = None
        self._guardrail: Optional[RewriteGuardrail] = None
        self._protected_span: Optional[ProtectedSpanRewriter] = None

    @property
    def company_extractor(self) -> FinalCompanyExtractor:
        return get_company_extractor()

    @property
    def drift_detector(self) -> DriftDetector:
        if self._drift_detector is None:
            config = get_config()
            self._drift_detector = DriftDetector(
                similarity_threshold=config.drift_similarity_threshold
            )
        return self._drift_detector

    @property
    def guardrail(self) -> RewriteGuardrail:
        if self._guardrail is None:
            self._guardrail = RewriteGuardrail()
        return self._guardrail

    @property
    def protected_span(self) -> ProtectedSpanRewriter:
        if self._protected_span is None:
            self._protected_span = ProtectedSpanRewriter()
        return self._protected_span

    def _rule_based_process(self, query: str) -> Tuple[str, str, float]:
        """
        규칙 기반 처리 (비용 0)

        Returns:
            (expanded_query, query_type, confidence)
        """
        query_type = classify_query_type(query)
        strategy = self.EXPANSION_STRATEGIES.get(query_type, self.EXPANSION_STRATEGIES["info"])

        expanded = query
        if strategy["expand_synonyms"]:
            for word, synonyms in SYNONYMS.items():
                if word in query and synonyms[0] not in expanded:
                    expanded = f"{expanded} {synonyms[0]}"

        # 규칙 기반 신뢰도 계산
        tokens = self.drift_detector.extract_important_tokens(query)
        has_entities = len(tokens.named_entities) > 0
        has_dates = len(tokens.date_expressions) > 0
        has_numbers = len(tokens.numbers) > 0

        # 구체적인 토큰이 많을수록 규칙 기반으로 충분
        confidence = 0.5
        if has_entities:
            confidence += 0.2
        if has_dates:
            confidence += 0.15
        if has_numbers:
            confidence += 0.15

        return expanded.strip(), query_type, min(confidence, 1.0)

    def extract_conditions(self, query: str) -> Dict[str, Any]:
        """
        [1선 방어] LLM을 호출하여 부가 조건 JSON만 추출

        LLM은 날짜/종목 값을 절대 결정하지 않고,
        컬럼 선택/시장 필터/정렬 등 '부가 조건'만 반환한다.

        Args:
            query: 사용자 원본 쿼리

        Returns:
            sanitized conditions dict
            실패 시 DEFAULT_CONDITIONS 반환
        """
        from .llm_client import get_llm_client

        logger.info("[HybridWriter] extract_conditions 시작")

        try:
            client = get_llm_client()
            if client is None:
                logger.info("[HybridWriter] OpenAI 미설정 - 기본 조건 사용")
                return DEFAULT_CONDITIONS.copy()

            # LLM 호출 (조건 JSON만 요청)
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": CONDITION_PROMPT},
                    {"role": "user", "content": query}
                ],
                temperature=0.0,
                max_tokens=200,
            )

            content = response.choices[0].message.content.strip()
            logger.debug(f"[extract_conditions] LLM 응답: {content}")

            # JSON 파싱
            # 마크다운 코드블록 제거
            if content.startswith("```"):
                lines = content.split("\n")
                content = "\n".join(
                    line for line in lines
                    if not line.startswith("```")
                )

            raw_conditions = json.loads(content)

            # sanitize 적용 (1선 방어 핵심)
            sanitized = sanitize_conditions(raw_conditions)
            logger.info(f"[extract_conditions] 조건 추출 성공: {sanitized}")
            return sanitized

        except json.JSONDecodeError as e:
            logger.warning(f"[extract_conditions] JSON 파싱 실패: {e}")
            return DEFAULT_CONDITIONS.copy()
        except Exception as e:
            logger.error(f"[extract_conditions] LLM 호출 오류: {e}")
            return DEFAULT_CONDITIONS.copy()

    def _llm_enhance(
        self,
        query: str,
        rule_result: str,
        stock_names: Optional[List[str]] = None
    ) -> Tuple[str, bool]:
        """
        LLM 기반 쿼리 개선 (OpenAI GPT 사용) + Guardrail

        Args:
            query: 원본 사용자 쿼리
            rule_result: 규칙 기반 처리 결과
            stock_names: 보호할 종목명 리스트

        Returns:
            (재작성된 쿼리, rewrite 성공 여부)
            - 성공: (LLM 결과, True)
            - 실패/무효화: (rule_result, False)

        주의:
            이 과정에서 드리프트가 발생할 수 있음
            Guardrail이 토큰 반복/종목명 손상 감지 시 원본 유지
        """
        from .llm_client import get_query_rewriter

        logger.info("[HybridWriter] LLM enhancement requested")
        stock_names = stock_names or []

        try:
            # 1. 종목명 보호 (placeholder 치환)
            protected_query = query
            placeholder_mapping = {}

            if stock_names:
                protected_query, placeholder_mapping = self.protected_span.protect_stock_names(
                    query, stock_names
                )
                if placeholder_mapping:
                    logger.debug(f"[HybridWriter] Protected spans: {placeholder_mapping}")

            # 2. LLM rewrite 실행
            rewriter = get_query_rewriter(aggressive=False)
            response = rewriter.rewrite(protected_query)

            if not response.success:
                logger.warning(f"[HybridWriter] LLM 재작성 실패: {response.error}")
                return rule_result, False

            rewritten = response.rewritten_query

            # 3. placeholder 복구
            if placeholder_mapping:
                rewritten, all_restored = self.protected_span.restore_stock_names(
                    rewritten, placeholder_mapping
                )
                if not all_restored:
                    logger.warning("[HybridWriter] Placeholder 복구 실패 → 원본 유지")
                    return rule_result, False

            # 4. Guardrail 검증
            is_valid, reason = self.guardrail.validate_rewrite(
                query, rewritten, stock_names
            )

            if not is_valid:
                logger.warning(f"[HybridWriter] Guardrail 무효화: {reason} → 원본 유지")
                return rule_result, False

            logger.info("[HybridWriter] LLM 재작성 성공: original=%s rewritten=%s", query_fingerprint(query), query_fingerprint(rewritten))
            return rewritten, True

        except Exception as e:
            logger.error(f"[HybridWriter] LLM 호출 오류: {e}")
            return rule_result, False

    def execute(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Hybrid Writer 실행

        Rule-first, LLM-fallback 원칙:
        1. 규칙 기반 처리 먼저
        2. confidence < threshold면 LLM 호출
        3. Guardrail로 LLM 결과 검증 (토큰 반복/종목명 손상 감지)
        """
        query = state.get("query", "")
        config = get_config()
        start_time = time.time()

        logger.info(f"[HybridWriter] 시작: mode={config.agent_mode.value}")

        # 토큰 추출
        tokens = self.drift_detector.extract_important_tokens(query)

        # 기업명 추출
        extracted_companies = []
        company_details = {}
        try:
            result = self.company_extractor.extract_companies(query, verbose=False)
            extracted_companies = result.companies
            company_details = {
                name: {
                    "stock_code": info.stock_code,
                    "corp_code": info.corp_code,
                    "sector": info.sector,
                    "market": info.market,
                }
                for name, info in result.company_details.items()
            }
        except Exception as e:
            logger.warning(f"[HybridWriter] 기업 추출 실패: {e}")

        # 규칙 기반 처리 (항상 먼저)
        method = "rule_based"
        rewrite_disabled = False
        expanded, query_type, confidence = self._rule_based_process(query)
        logger.debug(f"[HybridWriter] 규칙 기반: confidence={confidence:.2f}")

        # LLM 폴백 결정
        if config.is_llm_first():
            # LLM_FIRST: 항상 LLM 사용
            llm_result, llm_success = self._llm_enhance(query, expanded, extracted_companies)
            if llm_success:
                expanded = llm_result
                method = "llm_enhanced"
            else:
                # Guardrail 무효화 → 원본 유지
                rewrite_disabled = True
                logger.info("[HybridWriter] LLM 결과 무효화 → 규칙 기반 결과 사용")
        elif config.should_use_llm() and confidence < config.llm_confidence_threshold:
            # HYBRID: confidence 낮으면 LLM 폴백
            logger.info(f"[HybridWriter] LLM 폴백: confidence={confidence:.2f} < {config.llm_confidence_threshold}")
            llm_result, llm_success = self._llm_enhance(query, expanded, extracted_companies)
            if llm_success:
                expanded = llm_result
                method = "llm_enhanced"
            else:
                # Guardrail 무효화 → 원본 유지
                rewrite_disabled = True
                logger.info("[HybridWriter] LLM 결과 무효화 → 규칙 기반 결과 사용")

        # 날짜 보강
        if tokens.date_expressions:
            date = tokens.date_expressions[0]
            if date not in expanded:
                expanded = f"{date} {expanded}"

        # [1선 방어] LLM 조건 추출 (LLM 모드에서만)
        conditions = DEFAULT_CONDITIONS.copy()
        if config.should_use_llm():
            try:
                conditions = self.extract_conditions(query)
            except Exception as e:
                logger.warning(f"[HybridWriter] extract_conditions 실패: {e}")
                conditions = DEFAULT_CONDITIONS.copy()

        latency_ms = (time.time() - start_time) * 1000
        logger.info(f"[HybridWriter] 완료: method={method}, latency={latency_ms:.1f}ms")

        output = WriterOutput(
            primary_query=query,
            expanded_query=expanded,
            query_type=query_type,
            method=method,
            extracted_tokens=tokens,
            extracted_companies=extracted_companies,
            company_details=company_details,
            conditions=conditions,  # [1선 방어] 부가 조건
        )

        return {
            "writer_output": output,
            "agent_query": expanded,
            "query_type": query_type,
            "extracted_companies": extracted_companies,
            "company_details": company_details,
            "llm_conditions": conditions,  # [1선 방어] 부가 조건
            "_writer_method": method,
            "_writer_latency_ms": latency_ms,
            "_rewrite_disabled": rewrite_disabled,  # Guardrail 무효화 여부
            "writer_used": True,  # [진단] Writer 실행 계측
        }


class HybridCheckerAgent(BaseAgent):
    """
    Hybrid Checker 에이전트 (architecture.md 명세)

    1. 규칙 기반 체크
       - 중요 토큰 누락 검사 (숫자, 날짜, 종목명, 필터)
       - 유사도 계산

    2. 애매한 케이스만 LLM 확인
       - 의미적 의도 보존 검증

    판정 기준:
    - 숫자 누락 → NOT_OK
    - 날짜 누락 → NOT_OK
    - 종목명 누락 → NOT_OK
    - 유사도 < 0.7 → NOT_OK
    """

    def __init__(self):
        self._drift_detector: Optional[DriftDetector] = None

    @property
    def drift_detector(self) -> DriftDetector:
        if self._drift_detector is None:
            config = get_config()
            self._drift_detector = DriftDetector(
                similarity_threshold=config.drift_similarity_threshold
            )
        return self._drift_detector

    def _rule_based_check(
        self,
        original_tokens: ImportantTokens,
        agent_tokens: ImportantTokens,
        similarity: float
    ) -> Tuple[bool, List[str], float]:
        """
        규칙 기반 검증

        Returns:
            (is_ok, issues, confidence)
        """
        config = get_config()
        issues = []
        confidence = 0.9  # 기본 높은 신뢰도

        # 숫자 누락
        for num in original_tokens.numbers:
            if num not in agent_tokens.numbers:
                issues.append(f"숫자 누락: {num}")
                confidence -= 0.3

        # 날짜 누락
        for date in original_tokens.date_expressions:
            if date not in agent_tokens.date_expressions:
                issues.append(f"날짜 누락: {date}")
                confidence -= 0.25

        # 종목/시장 누락
        for entity in original_tokens.named_entities:
            if entity not in agent_tokens.named_entities:
                issues.append(f"종목/시장 누락: {entity}")
                confidence -= 0.3

        # 필터 누락
        for f in original_tokens.filters:
            if f not in agent_tokens.filters:
                issues.append(f"필터 조건 누락: {f}")
                confidence -= 0.2

        # 유사도 체크
        if similarity < config.drift_similarity_threshold:
            issues.append(f"유사도 낮음: {similarity:.2f}")
            confidence -= 0.3

        is_ok = len(issues) == 0
        return is_ok, issues, max(confidence, 0.0)

    def _llm_verify(self, original: str, agent: str) -> bool:
        """Ask the configured OpenAI-compatible client to verify intent.

        This path is reached only in ``hybrid``/``llm_first`` mode for an
        ambiguous rule score.  Missing credentials, provider errors, and
        malformed responses are handled conservatively as ``False``; the
        checker must never auto-approve a rewrite merely because an optional
        external service is unavailable.
        """
        from .llm_client import get_llm_client

        logger.info("[HybridChecker] LLM verification requested")
        client = get_llm_client()
        if client is None:
            logger.warning("[HybridChecker] LLM verifier unavailable; rejecting ambiguous rewrite")
            return False

        model = os.getenv("CHECKER_LLM_MODEL", "gpt-4o-mini")
        prompt = (
            "두 금융 질의의 날짜, 종목, 수치, 비교 대상과 필터 의도가 동일한지 판정하세요. "
            "표현만 달라진 것은 허용하지만 조건 추가·삭제·변경은 허용하지 않습니다. "
            "JSON 한 줄로만 답하세요: {\"verdict\":\"OK\"} 또는 "
            "{\"verdict\":\"NOT_OK\"}.\n"
            f"원본: {original}\n재작성: {agent}"
        )
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": "You verify semantic equivalence of Korean financial queries.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0,
                max_tokens=30,
            )
            content = (response.choices[0].message.content or "").strip()
            payload = json.loads(content)
            return str(payload.get("verdict", "")).upper() == "OK"
        except Exception as exc:
            logger.warning("[HybridChecker] LLM verification failed: %s", exc)
            return False

    def _suggest_fix(
        self,
        original: str,
        agent: str,
        missing: ImportantTokens
    ) -> str:
        """누락 토큰 포함한 수정 쿼리 제안"""
        fixed = agent
        for num in missing.numbers:
            if num not in fixed:
                fixed = f"{fixed} {num}"
        for date in missing.date_expressions:
            if date not in fixed:
                fixed = f"{date} {fixed}"
        for entity in missing.named_entities:
            if entity not in fixed:
                fixed = f"{entity} {fixed}"
        for f in missing.filters:
            if f not in fixed:
                fixed = f"{fixed} {f}"
        return fixed.strip()

    def execute(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Hybrid Checker 실행

        Rule-first, LLM-fallback 원칙:
        1. 규칙 기반 검증 먼저
        2. 애매한 케이스만 LLM 확인
        """
        original = state.get("query", "")
        agent = state.get("agent_query", "")
        config = get_config()

        logger.info(f"[HybridChecker] 시작: mode={config.agent_mode.value}")

        # 동일 쿼리
        if agent.strip() == original.strip():
            logger.info("[HybridChecker] 동일 쿼리 → OK")
            return {
                "checker_output": CheckerOutput(judgement=CheckerJudgement.OK, reasons=["동일 쿼리"]),
                "checker_judgement": "OK",
                "_drift_detected": False,
                "checker_used": True,  # [진단] Checker 실행 계측
            }

        # 토큰 추출
        original_tokens = self.drift_detector.extract_important_tokens(original)
        agent_tokens = self.drift_detector.extract_important_tokens(agent)
        similarity = self.drift_detector.calculate_similarity(original, agent)

        # 규칙 기반 검증
        is_ok, issues, confidence = self._rule_based_check(
            original_tokens, agent_tokens, similarity
        )
        logger.debug(f"[HybridChecker] 규칙 기반: is_ok={is_ok}, confidence={confidence:.2f}")

        # LLM 폴백 (애매한 케이스: 0.4 < confidence < 0.7)
        if config.should_use_llm() and 0.4 < confidence < config.llm_confidence_threshold:
            logger.info(f"[HybridChecker] LLM 검증 폴백: confidence={confidence:.2f}")
            is_ok = self._llm_verify(original, agent)
            if is_ok:
                issues = []

        if is_ok:
            logger.info(f"[HybridChecker] 판정: OK (similarity={similarity:.2f})")
            return {
                "checker_output": CheckerOutput(
                    judgement=CheckerJudgement.OK,
                    reasons=["의도 보존 확인", f"유사도: {similarity:.2f}"]
                ),
                "checker_judgement": "OK",
                "_drift_detected": False,
                "checker_used": True,  # [진단] Checker 실행 계측
            }
        else:
            logger.warning(f"[HybridChecker] 판정: NOT_OK, issues={issues}")

            missing = ImportantTokens(
                numbers=[n for n in original_tokens.numbers if n not in agent_tokens.numbers],
                date_expressions=[d for d in original_tokens.date_expressions if d not in agent_tokens.date_expressions],
                named_entities=[e for e in original_tokens.named_entities if e not in agent_tokens.named_entities],
                filters=[f for f in original_tokens.filters if f not in agent_tokens.filters],
            )
            fixed = self._suggest_fix(original, agent, missing)

            return {
                "checker_output": CheckerOutput(
                    judgement=CheckerJudgement.NOT_OK,
                    reasons=issues,
                    fixed_query=fixed,
                    missing_tokens=missing,
                ),
                "checker_judgement": "NOT_OK",
                "fixed_query": fixed,
                "_drift_detected": True,
                "checker_used": True,  # [진단] Checker 실행 계측
            }


class AgentOrchestrator:
    """
    멀티 에이전트 오케스트레이터 (architecture.md 플로우)

    Flow:
    1. HybridWriter가 agent_query 생성
    2. HybridChecker가 두 쿼리 비교
    3. NOT_OK면 수정 또는 original 사용
    4. 메트릭 기록
    """

    def __init__(self):
        self.writer = HybridWriterAgent()
        self.checker = HybridCheckerAgent()
        self.metrics = get_metrics_collector()

    def process_query(
        self,
        original_query: str,
        max_retries: int = 1,
        skip_checker: bool = False
    ) -> Dict[str, Any]:
        """
        쿼리 처리 메인 플로우

        Returns:
            {
                "final_query": str,
                "used_agent_query": bool,
                "writer_output": WriterOutput,
                "checker_output": CheckerOutput,
            }
        """
        query_id = str(uuid.uuid4())[:8]
        start_time = time.time()

        logger.info(f"[Orchestrator] 시작: query_id={query_id}, skip_checker={skip_checker}")
        state = {"query": original_query}

        # Writer 실행
        writer_result = self.writer.execute(state)
        state.update(writer_result)

        # Checker 실행 (skip_checker가 True면 스킵)
        if skip_checker:
            logger.info("[Orchestrator] Checker 스킵 (skip_checker=True)")
            checker_result = {
                "checker_output": None,
                "checker_judgement": "SKIPPED",
                "_drift_detected": False,
                "checker_used": False,  # [진단] Checker 미실행
            }
            state.update(checker_result)
        else:
            checker_result = self.checker.execute(state)
            state.update(checker_result)

        judgement = state.get("checker_judgement", "NOT_OK")
        drift_detected = state.get("_drift_detected", False)

        if judgement == "OK" or judgement == "SKIPPED":
            # OK면 agent_query 사용, SKIPPED면 Checker 없이 agent_query 직접 사용
            final_query = state.get("agent_query", original_query)
            used_agent = True
        else:
            # 재시도
            if max_retries > 0 and state.get("fixed_query"):
                state["agent_query"] = state["fixed_query"]
                retry = self.checker.execute(state)
                if retry.get("checker_judgement") == "OK":
                    final_query = state["fixed_query"]
                    used_agent = True
                    drift_detected = False
                else:
                    final_query = original_query
                    used_agent = False
            else:
                final_query = original_query
                used_agent = False

        # 메트릭 기록
        latency_ms = (time.time() - start_time) * 1000
        method = state.get("_writer_method", "rule_based")
        query_type = state.get("query_type", "unknown")
        self.metrics.record_query(
            query_id=query_id,
            method=method,
            latency_ms=latency_ms,
            drift_detected=drift_detected,
            query_type=query_type,
            llm_calls=1 if method == "llm_enhanced" else 0,
        )

        logger.info(f"[Orchestrator] 완료: used_agent={used_agent}, latency={latency_ms:.1f}ms")

        return {
            "final_query": final_query,
            "used_agent_query": used_agent,
            "writer_output": state.get("writer_output"),
            "checker_output": state.get("checker_output"),
        }

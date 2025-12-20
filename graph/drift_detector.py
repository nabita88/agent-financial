"""
Drift Detection Module for Query Validation

아키텍처 문서 기반 구현:
- 원본 쿼리(original_query)와 에이전트 쿼리(agent_query) 비교
- 중요 토큰 누락 감지
- 드리프트 판정 및 방어
- config 기반 threshold 사용

Updated: 2024-12 - P0/P1/P2/P3 안정성 개선
- P0: alias/DB 의존성 안전화 (예외 시에도 서비스 계속)
- P1: 날짜/기간 토큰 추출 확장 (detect_date_range 통합)
- P2: 유사도 규칙 완화 (token_drift 중심, similarity는 보조)
- P3: 순서 유지 dedup (재현성 개선)
"""
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field

from lastsa.company_extractor.modules.aliases import alias_occurs_in_text

from .patterns import (
    DATE_PATTERNS,
    TIME_OF_DAY_KEYWORDS,
    MARKET_PATTERNS,
    match_patterns,
    detect_date_range,  # P1: 재사용
    extract_filter_tokens_from_all_patterns,  # Filter Token Registry
)


@dataclass
class ImportantTokens:
    """중요 토큰 구조체 (queryfInit.md 섹션 4-1)"""
    numbers: List[str] = field(default_factory=list)          # 가격, 퍼센트, 기간
    date_expressions: List[str] = field(default_factory=list) # 날짜, 시간대
    named_entities: List[str] = field(default_factory=list)   # 종목명, 시장
    filters: List[str] = field(default_factory=list)          # 조건 필터 (registry 원문)
    semantic_filters: List[str] = field(default_factory=list) # 동의어 비교용 canonical 개념


@dataclass
class DriftCheckResult:
    """드리프트 검사 결과"""
    is_drift: bool
    reasons: List[str] = field(default_factory=list)
    missing_tokens: Optional[ImportantTokens] = None
    similarity_score: Optional[float] = None
    # P2: 판단 근거 명확화
    token_drift: bool = False
    similarity_triggered: bool = False
    drift_reason: str = "no_drift"  # 'token_drift' | 'similarity_hard_cutoff' | 'no_drift'




_DOMAIN_ENTITY_ALIASES = {
    "sector:semiconductor": ("반도체",),
    "sector:battery": ("2차전지", "이차전지"),
    "sector:bio": ("바이오",),
    "metric:macd": ("macd",),
    "metric:stochastic": ("스토캐스틱",),
    "metric:bollinger": ("볼린저밴드", "볼린저 밴드"),
    "metric:moving_average": ("이동평균선", "이평선"),
    "metric:per": ("per",),
    "metric:pbr": ("pbr",),
    "metric:roe": ("roe",),
    "metric:market_cap": ("시가총액", "시총"),
}

_SEMANTIC_CONCEPT_ALIASES = {
    "concept:sharp_rise": ("급등", "등락률 높은", "등락률이 높은", "크게 오른"),
    "concept:low_price": ("저가주", "저가 종목", "주가 낮은", "주가가 낮은"),
    "concept:large_cap": ("대형주", "시가총액 상위", "시총 상위"),
}

_UNIT_MULTIPLIERS = {
    "천": Decimal("1000"),
    "만": Decimal("10000"),
    "억": Decimal("100000000"),
    "조": Decimal("1000000000000"),
}


def _format_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        return str(int(normalized))
    return format(normalized, "f").rstrip("0").rstrip(".")


def _extract_canonical_numbers(query: str) -> List[str]:
    """Extract numbers while normalizing %, 퍼센트 and Korean units."""
    tokens: List[str] = []
    pattern = re.compile(
        r"(?<![A-Za-z0-9가-힣])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
        r"\s*(퍼센트|%|천|만|억|조)?"
    )
    for match in pattern.finditer(query):
        raw_number, unit = match.groups()
        try:
            value = Decimal(raw_number.replace(",", ""))
        except InvalidOperation:
            continue
        if unit in _UNIT_MULTIPLIERS:
            value *= _UNIT_MULTIPLIERS[unit]
        tokens.append(_format_decimal(value))
    return _dedup_keep_order(tokens)


def _canonical_date_token(token: str) -> str:
    value = re.sub(r"\s+", "", token.strip())
    full_korean = re.fullmatch(r"(\d{4})년(\d{1,2})월(\d{1,2})일", value)
    if full_korean:
        y, m, d = map(int, full_korean.groups())
        return f"{y:04d}-{m:02d}-{d:02d}"
    short_korean = re.fullmatch(r"(\d{1,2})월(\d{1,2})일", value)
    if short_korean:
        m, d = map(int, short_korean.groups())
        return f"{m:02d}-{d:02d}"
    full_numeric = re.fullmatch(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", value)
    if full_numeric:
        y, m, d = map(int, full_numeric.groups())
        return f"{y:04d}-{m:02d}-{d:02d}"
    short_numeric = re.fullmatch(r"(\d{1,2})[-./](\d{1,2})", value)
    if short_numeric:
        m, d = map(int, short_numeric.groups())
        return f"{m:02d}-{d:02d}"
    return value.lower()


def _date_is_preserved(original: str, agent_dates: List[str]) -> bool:
    canonical = _canonical_date_token(original)
    candidates = [_canonical_date_token(item) for item in agent_dates]
    if canonical in candidates:
        return True
    # A short month/day token is preserved by a full ISO date with the same suffix.
    if re.fullmatch(r"\d{2}-\d{2}", canonical):
        return any(item.endswith(f"-{canonical}") for item in candidates)
    return False


def _canonical_filter_token(token: str) -> str:
    normalized = re.sub(r"\s+", " ", token.strip().lower())
    if token in {"급등", "concept:sharp_rise"}:
        return "concept:sharp_rise"
    # The numeric value is verified independently by ``numbers``.  Treat
    # surface variants such as ``5% 상승``, ``5% 이상 상승`` and
    # ``상승률 5퍼센트`` as the same directional filter.
    if any(word in normalized for word in ("상승", "오른", "올랐", "급등")):
        return "direction:up"
    if any(word in normalized for word in ("하락", "내린", "떨어진", "급락")):
        return "direction:down"
    return normalized


def _semantic_concepts(query: str) -> List[str]:
    lowered = query.lower()
    found: List[str] = []
    for canonical, aliases in _SEMANTIC_CONCEPT_ALIASES.items():
        if any(alias.lower() in lowered for alias in aliases):
            found.append(canonical)
    return found


def _domain_entities(query: str) -> List[str]:
    lowered = query.lower()
    found: List[str] = []
    for canonical, aliases in _DOMAIN_ENTITY_ALIASES.items():
        if any(alias.lower() in lowered for alias in aliases):
            found.append(canonical)
    return found


def _dedup_keep_order(xs: List[str]) -> List[str]:
    """P3: 순서 유지 중복 제거 (재현성 보장)"""
    return list(dict.fromkeys(xs))


class DriftDetector:
    """
    쿼리 드리프트 감지기 (architecture.md 명세)

    전략:
    - 숫자, 고유명사, 기간/시간대, 필터 조건 보존 검증
    - 임베딩 유사도 + 토큰 누락 체크
    - config 기반 threshold (DRIFT_SIMILARITY_THRESHOLD 환경변수)

    P0 안전성:
    - alias_to_official 접근 실패 시 {}로 진행
    - company_extractor 생성 실패 시 None으로 진행
    """

    def __init__(
        self,
        similarity_threshold: Optional[float] = None,
        similarity_hard_cutoff: Optional[float] = None,
        token_only_mode: Optional[bool] = None,
    ):
        """
        Args:
            similarity_threshold: 유사도 임계치 (기본 config에서 로드)
            similarity_hard_cutoff: 유사도 하드 컷오프 (기본 0.30)
            token_only_mode: True면 토큰 드리프트만 판정 (유사도는 로그만)
        """
        from .config import get_config
        config = get_config()

        self.similarity_threshold = (
            similarity_threshold
            if similarity_threshold is not None
            else config.drift_similarity_threshold
        )
        self.similarity_hard_cutoff = (
            similarity_hard_cutoff
            if similarity_hard_cutoff is not None
            else config.drift_similarity_hard_cutoff
        )
        self.token_only_mode = (
            token_only_mode
            if token_only_mode is not None
            else config.drift_token_only_mode
        )

        # P0: company_extractor 초기화를 try/except로 감싸기
        self._company_extractor = None
        self._company_extractor_init_error: Optional[str] = None
        self._alias_cache: Optional[Dict[str, str]] = None

    @property
    def company_extractor(self):
        """
        Lazy initialization with P0 safety
        - 첫 사용 시에만 FinalCompanyExtractor 초기화
        - 실패 시 None 유지, _safe_alias_to_official()이 {}를 반환
        """
        if self._company_extractor is None and self._company_extractor_init_error is None:
            try:
                from lastsa.company_extractor import FinalCompanyExtractor
                from database.connection import get_db_config
                self._company_extractor = FinalCompanyExtractor(db_config=get_db_config())
            except Exception as e:
                # P0: 초기화 실패해도 서비스 계속
                self._company_extractor_init_error = str(e)
                self._company_extractor = None
        return self._company_extractor

    def _safe_alias_to_official(self) -> Dict[str, str]:
        """Load the alias SSOT directly without opening a database connection."""
        # Once legacy extractor initialization has explicitly failed, preserve
        # the resilience contract: alias lookup is disabled rather than hiding
        # the failure with a second source. Normal offline startup still reads
        # the JSON SSOT without touching the database.
        if self._company_extractor_init_error is not None:
            return {}
        if self._alias_cache is not None:
            return self._alias_cache

        mapping: Dict[str, str] = {}
        try:
            alias_path = Path(__file__).resolve().parent.parent / "lastsa" / "sysm" / "normalized_aliases.json"
            with alias_path.open("r", encoding="utf-8") as file:
                source = json.load(file)
            if isinstance(source, dict):
                for official_name, aliases in source.items():
                    if not isinstance(official_name, str):
                        continue
                    mapping[official_name] = official_name
                    if isinstance(aliases, list):
                        for alias in aliases:
                            if isinstance(alias, str) and alias.strip():
                                mapping[alias] = official_name
                # Common colloquial abbreviation missing from the historical
                # alias export. Keep it explicit and testable.
                if "SK하이닉스" in source:
                    mapping.setdefault("하닉", "SK하이닉스")
        except Exception:
            # Legacy extractor remains a defensive fallback for unusual layouts.
            try:
                extractor = self.company_extractor
                if extractor is not None:
                    mapping = dict(extractor.alias_to_official)
            except Exception:
                mapping = {}

        self._alias_cache = mapping
        return mapping

    def extract_important_tokens(
        self,
        query: str,
        parsed_dates: Optional[List[str]] = None,
    ) -> ImportantTokens:
        """
        쿼리에서 중요 토큰 추출 (queryfInit.md 섹션 4-1)

        절대 바뀌면 안 되는 요소:
        - 숫자: 가격, 퍼센트, 거래량, 시간
        - 고유명사: 종목명, 시장명
        - 기간/시간대: 날짜, 점심/저녁 등
        - 필터 조건: 이상/이하, 상승/하락

        Args:
            query: 쿼리 문자열
            parsed_dates: query_parser가 이미 파싱한 날짜 (state에서 전달)
        """
        tokens = ImportantTokens()

        # 숫자 추출: %, 퍼센트, 만/억/조 단위를 같은 값으로 정규화
        tokens.numbers = _extract_canonical_numbers(query)

        # 날짜/시간대 추출 (from patterns.py)
        tokens.date_expressions = match_patterns(query, DATE_PATTERNS)

        # P1: query_parser가 파싱한 날짜를 우선 추가
        if parsed_dates:
            tokens.date_expressions.extend(parsed_dates)

        # P1: detect_date_range 통합 (YY.MM~YY.MM 등)
        try:
            date_range = detect_date_range(query)
            if date_range:
                start_date, end_date = date_range
                tokens.date_expressions.append(start_date)
                tokens.date_expressions.append(end_date)
        except Exception:
            pass  # P0: 실패해도 계속 진행

        # 시간대 키워드 추가
        for kw in TIME_OF_DAY_KEYWORDS:
            if kw in query:
                tokens.date_expressions.append(kw)

        # 종목/시장명 및 금융 도메인 핵심 엔티티 추출
        tokens.named_entities = match_patterns(query, MARKET_PATTERNS)
        tokens.named_entities.extend(_domain_entities(query))

        # P0: 약어 해석 (안전하게 접근)
        alias_map = self._safe_alias_to_official()
        for alias, official_name in alias_map.items():
            if alias_occurs_in_text(alias, query):
                tokens.named_entities.append(official_name)

        # 필터 조건 추출 (Filter Token Registry 통합)
        # router/patterns에서 쓰는 모든 키워드/정규식을 한 번에 추출
        tokens.filters = extract_filter_tokens_from_all_patterns(query)
        tokens.semantic_filters = _semantic_concepts(query)

        # P3: 순서 유지 중복 제거 (재현성 보장)
        # NOTE: extract_filter_tokens_from_all_patterns가 이미 순서 유지 dedup을 하므로
        # filters는 추가 dedup 불필요하지만, 일관성을 위해 유지
        tokens.numbers = _dedup_keep_order(tokens.numbers)
        tokens.date_expressions = _dedup_keep_order(tokens.date_expressions)
        tokens.named_entities = _dedup_keep_order(tokens.named_entities)
        tokens.filters = _dedup_keep_order(tokens.filters)
        tokens.semantic_filters = _dedup_keep_order(tokens.semantic_filters)

        return tokens

    def check_token_drift(
        self,
        original_tokens: ImportantTokens,
        agent_tokens: ImportantTokens
    ) -> Tuple[bool, List[str], ImportantTokens]:
        """
        토큰 누락 여부 검사 (queryfInit.md 섹션 4-1)

        Returns:
            (is_drift, reasons, missing_tokens)
        """
        is_drift = False
        reasons = []
        missing = ImportantTokens()

        # 숫자 누락 검사 (가격, 퍼센트 등)
        for num in original_tokens.numbers:
            if num not in agent_tokens.numbers:
                is_drift = True
                missing.numbers.append(num)
                reasons.append(f"숫자 누락: {num}")

        # 날짜/시간대 누락 검사
        for date_expr in original_tokens.date_expressions:
            if not _date_is_preserved(date_expr, agent_tokens.date_expressions):
                is_drift = True
                missing.date_expressions.append(date_expr)
                reasons.append(f"날짜/시간대 누락: {date_expr}")

        # P0: alias_to_official 안전하게 접근
        alias_map = self._safe_alias_to_official()

        # 종목/시장명 누락 검사
        for entity in original_tokens.named_entities:
            if entity not in agent_tokens.named_entities:
                # 약어 → 정식명 변환 허용
                alias_matched = False
                if entity in alias_map:
                    official_name = alias_map[entity]
                    if official_name in agent_tokens.named_entities:
                        alias_matched = True

                if not alias_matched:
                    is_drift = True
                    missing.named_entities.append(entity)
                    reasons.append(f"종목/시장명 누락: {entity}")

        # 필터 조건 누락 검사 (이상/이하 등)
        agent_filter_set = {
            _canonical_filter_token(token)
            for token in (agent_tokens.filters + agent_tokens.semantic_filters)
        }
        for filter_token in (original_tokens.filters + original_tokens.semantic_filters):
            if _canonical_filter_token(filter_token) not in agent_filter_set:
                is_drift = True
                missing.filters.append(filter_token)
                reasons.append(f"필터 조건 누락: {filter_token}")

        return is_drift, reasons, missing

    def calculate_similarity(self, original: str, agent: str) -> float:
        """Return a lightweight lexical Jaccard similarity score.

        Only unambiguous surface synonyms are normalized. In particular,
        ``가격`` and ``주가`` are equivalent, while ``종가`` remains distinct
        because it has a narrower financial meaning.
        """
        synonym_map = {
            "가격": "주가",
            "현재가": "주가",
        }

        def tokenize(text: str) -> set[str]:
            return {
                synonym_map.get(token, token)
                for token in re.findall(r'[\w가-힣]+', text.lower())
            }

        original_words = tokenize(original)
        agent_words = tokenize(agent)

        if not original_words:
            return 1.0
        if not agent_words:
            return 0.0

        intersection = original_words & agent_words
        union = original_words | agent_words
        return len(intersection) / len(union) if union else 0.0

    def detect_drift(
        self,
        original_query: str,
        agent_query: str,
        parsed_dates: Optional[List[str]] = None,
    ) -> DriftCheckResult:
        """
        드리프트 감지 메인 함수 (queryfInit.md 섹션 4-2)

        검사 순서:
        1. 중요 토큰 추출
        2. 토큰 누락 검사
        3. 유사도 계산
        4. 종합 판정 (P2: token_drift 중심, similarity는 보조)

        Args:
            original_query: 원본 쿼리
            agent_query: 에이전트 쿼리
            parsed_dates: query_parser가 파싱한 날짜 리스트

        Returns:
            DriftCheckResult: 드리프트 여부, 사유, 누락 토큰
        """
        # 1. 토큰 추출
        original_tokens = self.extract_important_tokens(original_query, parsed_dates)
        agent_tokens = self.extract_important_tokens(agent_query)

        # 2. 토큰 누락 검사
        token_drift, reasons, missing_tokens = self.check_token_drift(
            original_tokens, agent_tokens
        )

        # 3. 유사도 계산
        similarity = self.calculate_similarity(original_query, agent_query)

        # P2: 개선된 종합 판정
        # - token_drift: 하드 드리프트 (우선)
        # - similarity < hard_cutoff: 극단적으로 낮을 때만 drift
        # - token_only_mode: 유사도는 로그만

        similarity_triggered = False
        drift_reason = "no_drift"

        if token_drift:
            is_drift = True
            drift_reason = "token_drift"
        elif self.token_only_mode:
            # 토큰 드리프트만 판정, 유사도는 로그만
            is_drift = False
            drift_reason = "no_drift"
        elif similarity < self.similarity_hard_cutoff:
            # A low lexical score alone is unreliable for aliases, unit/date
            # conversions and short technical terms. Only use it when the
            # original query has no preserved critical token to anchor intent.
            has_critical_tokens = any((
                original_tokens.numbers,
                original_tokens.date_expressions,
                original_tokens.named_entities,
                original_tokens.filters,
                original_tokens.semantic_filters,
            ))
            if has_critical_tokens:
                is_drift = False
                drift_reason = "no_drift"
            else:
                is_drift = True
                similarity_triggered = True
                drift_reason = "similarity_hard_cutoff"
                reasons.append(
                    f"유사도 극도로 낮음: {similarity:.2f} < {self.similarity_hard_cutoff}"
                )
        else:
            is_drift = False
            drift_reason = "no_drift"

        return DriftCheckResult(
            is_drift=is_drift,
            reasons=reasons,
            missing_tokens=missing_tokens if token_drift else None,
            similarity_score=similarity,
            token_drift=token_drift,
            similarity_triggered=similarity_triggered,
            drift_reason=drift_reason,
        )

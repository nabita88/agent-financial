"""
Common Patterns Module for Query Processing

Centralized regex patterns and keywords used across:
- query_parser.py
- drift_detector.py
- router.py
- agents.py

This eliminates duplication and ensures consistency.
"""
import re
from typing import List, Dict, Optional, Tuple

from .date_parsing import parse_date_range_expression


# ═══════════════════════════════════════════════════════════════════════════
# Date Patterns
# ═══════════════════════════════════════════════════════════════════════════

DATE_PATTERNS = [
    r'(\d{4}[./-]\d{1,2}[./-]\d{1,2})',       # 2025-12-12, 2025/12/12, 2025.12.12
    r'(\d{2}[./-]\d{1,2}[./-]\d{1,2})',         # 25-12-12, 25/12/12, 25.12.12
    r'(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)',     # 2025년 12월 12일
    r'(오늘|어제|그제|그저께)',                       # relative date
    r'(\d+일\s*전)',                                 # N days ago
    r'(\d{1,2}월\s*\d{1,2}일)',                    # 12월 12일
    r'(?<![\d./-])(\d{1,2}[./-]\d{1,2})(?![\d./-])',  # 12/12, 12-12, 12.12
]

TIME_OF_DAY_KEYWORDS = ["점심", "저녁", "아침", "주말", "평일", "런치", "디너"]

def detect_date_range(query: str) -> Optional[Tuple[str, str]]:
    """Detect and calendar-validate a date range."""
    parsed = parse_date_range_expression(query)
    if parsed.value:
        return parsed.value
    return None


# ═══════════════════════════════════════════════════════════════════════════
# Number Patterns (price, percentage, volume)
# ═══════════════════════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════════════════════
# Entity Patterns (stock names, markets)
# ═══════════════════════════════════════════════════════════════════════════

MARKET_PATTERNS = [
    r'(KOSPI|KOSDAQ|코스피|코스닥)',              # Markets
]


# ═══════════════════════════════════════════════════════════════════════════
# Filter/Condition Patterns
# ═══════════════════════════════════════════════════════════════════════════

CONDITION_KEYWORDS = ["이상", "이하", "초과", "미만"]

DIRECTION_KEYWORDS = ["상승", "하락", "급등", "급락"]

TECHNICAL_SIGNAL_KEYWORDS = {
    "GOLDEN_CROSS": ["골든크로스", "골든 크로스", "골드크로스", "골드 크로스", "GOLDEN"],
    "DEAD_CROSS": ["데드크로스", "데드 크로스", "DEAD"],
    "RSI_OVERBOUGHT": ["과매수", "overbought"],
    "RSI_OVERSOLD": ["과매도", "oversold"],
}

# Cross count query patterns: "몇 번", "몇번", "몇 회", "횟수"
CROSS_COUNT_KEYWORDS = ["몇 번", "몇번", "몇 회", "횟수", "몇 차례"]

# Integrated cross pattern: "골든크로스 또는 데드크로스", "크로스"
INTEGRATED_CROSS_KEYWORDS = ["또는", "혹은", "및", "이나"]


def _normalize_cross_keywords(query: str) -> str:
    """Normalize cross keywords by removing spaces"""
    return (query.replace("골든 크로스", "골든크로스")
            .replace("골드 크로스", "골든크로스")
            .replace("골드크로스", "골든크로스")
            .replace("데드 크로스", "데드크로스"))


def detect_cross_count_query(query: str) -> bool:
    """Detect if query is asking for cross event count"""
    # Normalize spacing in cross keywords
    normalized = _normalize_cross_keywords(query)
    # Must have cross keywords and count keywords
    has_cross = any(kw in normalized for kw in ["골든크로스", "데드크로스", "크로스"])
    has_count = any(kw in query for kw in CROSS_COUNT_KEYWORDS)
    return has_cross and has_count


def detect_integrated_cross(query: str) -> bool:
    """Detect if query asks for both golden and dead cross"""
    # Normalize spacing in cross keywords
    normalized = _normalize_cross_keywords(query)
    has_both = ("골든크로스" in normalized and "데드크로스" in normalized) or \
               (any(kw in query for kw in INTEGRATED_CROSS_KEYWORDS) and "크로스" in normalized)
    return has_both

FILTER_PATTERNS = [
    r'(이상|이하)',                               # Condition direction
    r'(상승|하락|급등|급락)',                     # Price direction
    r'(과매수|과매도)',                           # RSI status
    r'(골든크로스|데드크로스)',                   # Technical signals
    r'(전날대비|전일대비)',                       # Comparison base
    r'(매수|매도|순매수|순매도|매수세|매도세)',   # Trade actions
]

# Trade action keywords (for routing/filtering)
TRADE_ACTION_KEYWORDS = ['매수', '매도', '순매수', '순매도', '매수세', '매도세']


# ═══════════════════════════════════════════════════════════════════════════
# Comparison Patterns (for compare_stocks feature)
# ═══════════════════════════════════════════════════════════════════════════

# Comparison metrics mapping
COMPARE_METRICS = {
    "거래량": "volume",
    "volume": "volume",
    "시총": "market_cap",
    "시가총액": "market_cap",
    "market_cap": "market_cap",
    "종가": "close_price",
    "주가": "close_price",
    "가격": "close_price",
    "close_price": "close_price",
    "등락률": "change_rate",
    "수익률": "change_rate",
    "변동률": "change_rate",
    "시가": "open_price",
    "고가": "high_price",
    "저가": "low_price",
}


# ═══════════════════════════════════════════════════════════════════════════
# Market Index Patterns (for Task 7)
# ═══════════════════════════════════════════════════════════════════════════

# Index code mapping (supports KOSPI, KOSDAQ indices)
INDEX_CODE_MAPPING = {
    "KOSPI": "KOSPI",
    "코스피": "KOSPI",
    "KOSDAQ": "KOSDAQ",
    "코스닥": "KOSDAQ",
}

# Market index query keywords
INDEX_QUERY_KEYWORDS = ["지수", "인덱스", "index"]


def detect_market_index_query(query: str) -> bool:
    """
    Detect if query is asking for market index information.

    Examples:
        "2024-12-20 KOSPI 지수는?" -> True
        "코스피 지수 알려줘" -> True
        "삼성전자 주가" -> False
    """
    query_upper = query.upper()
    # Check for index keywords
    has_index_keyword = any(kw in query or kw.upper() in query_upper for kw in INDEX_QUERY_KEYWORDS)
    # Check for market keywords
    has_market = any(mk in query or mk.upper() in query_upper for mk in INDEX_CODE_MAPPING.keys())

    return has_index_keyword and has_market


def extract_index_query_info(query: str) -> Optional[Dict[str, str]]:
    """
    Extract index query information from query.

    Returns:
        Dict with 'index_code' and optionally 'trade_date', or None
    """
    result: Dict[str, str] = {}

    # Extract date if present
    date_match = re.search(r'(\d{4}-\d{2}-\d{2})', query)
    if date_match:
        result["trade_date"] = date_match.group(1)

    # Extract market/index code
    query_upper = query.upper()
    for korean_or_eng, code in INDEX_CODE_MAPPING.items():
        if korean_or_eng in query or korean_or_eng.upper() in query_upper:
            result["index_code"] = code
            break

    if "index_code" in result:
        return result
    return None


# ═══════════════════════════════════════════════════════════════════════════
# Task Routing Keywords
# ═══════════════════════════════════════════════════════════════════════════

# Task 7: Market Index (highest priority for index queries)
TASK7_KEYWORDS = ["지수", "인덱스"]

# Task 6: Compare stocks (highest priority for compare queries)
TASK6_KEYWORDS = ["비교", "둘 중", "더 큰", "더 높은", "더 많은", "누가", "vs", "VS"]

TASK5_KEYWORDS = [
    "매매 패턴", "위험 분석", "투자 위험", "투자 리스크", "리스크 분석",
    "투자 패턴", "투자 성향", "포트폴리오 리스크", "위험 알림",
]

TASK3_KEYWORDS = [
    "RSI", "rsi", "볼린저", "이동평균", "MA", "ma", "과매수", "과매도",
    "골든크로스", "골든 크로스", "골드크로스", "골드 크로스",
    "데드크로스", "데드 크로스",
    "이평선 크로스", "이평 교차", "이평선 교차",
]

TASK9_KEYWORDS = ["대형주", "중형주", "소형주", "시총등급", "시가총액 등급"]

# Queries represented in the historical benchmark as Repository-undefined.
# The public rule-only demo must reject these explicitly instead of routing to
# a superficially similar executor and returning a misleading result.
UNSUPPORTED_REPOSITORY_PATTERNS = {
    "ranking": re.compile(r'(?:거래량|종가|시가|고가|저가|등락률)\s*상위\s*\d+\s*(?:개)?\s*종목'),
    "market_count": re.compile(r'(?:코스피|코스닥|KOSPI|KOSDAQ)\s*종목\s*수', re.IGNORECASE),
    "name_contains": re.compile(r'종목명에\s*.+?\s*포함(?:된|하는)?\s*종목'),
    "same_ohlc": re.compile(r'(?:고가|저가)와\s*종가가\s*같은\s*종목'),
    "sector_list": re.compile(r'(?:섹터|업종)\s*종목\s*(?:목록|리스트|보여|알려)'),
}


def detect_unsupported_repository_query(query: str) -> Optional[str]:
    """Return a stable reason code for an explicitly unsupported query."""
    for reason, pattern in UNSUPPORTED_REPOSITORY_PATTERNS.items():
        if pattern.search(query):
            return reason
    return None


TASK2_PATTERNS = [
    r'(?:거래량|체결량)\s*\d[\d,]*\s*(?:만|천)?\s*주?\s*(?:이상|이하|초과|미만)',
    r'\d+[%원만억]\s*(이상|이하)',                # 5% 이상, 100만원 이상
    r'(등락률|상승률|수익률|변동률)\s*[+-]?\d+(?:\.\d+)?\s*%?\s*(이상|이하|초과|미만)',
    r'\d+(?:\.\d+)?\s*%\s*(?:넘게|이상|초과|미만|이하)?\s*(?:오른|올랐|상승|하락|내린|떨어진)',
    r'거래량.*증가',
    r'종가.*이상.*이하',
    # =========================================================================
    # 확장된 Task2 패턴: 거래량 배수/폭증 표현
    # =========================================================================
    r'거래량.*\d+(\.\d+)?배',                    # 거래량 3배, 거래량 1.5배
    r'거래량.*(폭증|급증|폭발|터짐|터진)',        # 거래량 폭증
    r'(전날|전일|전일비|전일대비|어제대비).*거래량',  # 전일대비 거래량
    r'거래량.*(전날|전일|전일비|전일대비|어제대비)',  # 거래량 전일대비
    r'\d+(\.\d+)?배.*(넘|이상|뛴|터)',           # 3배 넘긴, 2배 이상
    # 마감가/마감 관련 (종가 처리용)
    r'마감가.*[원만억]',                          # 마감가 1만원
    r'마감\s*(기준|시|때)',                       # 마감 기준
    # =========================================================================
    # 가격 범위 + 리스트 쿼리 (종가가 있어도 Task2로 라우팅)
    # "종가 1만원에서 5만원 사이인 주식 목록" 등
    # =========================================================================
    # 가격 범위 표현 (사이, 에서~까지)
    r'\d+만?원?.*에서.*\d+만?원?.*사이',           # 1만원에서 5만원 사이
    r'\d+만?원?.*부터.*\d+만?원?.*까지',           # 1만원부터 5만원까지
    r'\d+만?원?\s*~\s*\d+만?원?',                 # 1만원~5만원, 10000~50000
    # 리스트 의도 + 가격 조건
    r'(종가|가격|주가).*(목록|종목|주식|뽑아|보여|찾아|리스트)',  # 종가...목록 뽑아줘
    r'(목록|종목|주식|리스트).*(종가|가격|주가)',  # 주식 목록...종가
    # 가격 범위 + 리스트 복합 패턴
    r'\d+만?원?.*사이.*(종목|주식|목록|뽑아|찾아|보여)',  # X원 사이인 종목
    r'(종목|주식|목록).*(사이|범위)',             # 종목...사이/범위
]


# ═══════════════════════════════════════════════════════════════════════════
# Query Type Classification Keywords
# ═══════════════════════════════════════════════════════════════════════════

QUERY_TYPE_KEYWORDS = {
    "condition": ["이상", "이하", "초과", "미만"],
    "navigation": ["지난", "이전", "기록", "히스토리", "다시", "과거", "내역"],
    "concept": ["분석", "전략", "추천", "어떻게"],
    "info": [],  # default
}


# ═══════════════════════════════════════════════════════════════════════════
# Synonym Expansion (for agents.py)
# ═══════════════════════════════════════════════════════════════════════════

SYNONYMS = {
    "상승": ["급등", "오름", "상향", "플러스"],
    "하락": ["급락", "내림", "하향", "마이너스"],
    "종가": ["마감가", "closing price", "종가격"],
    "거래량": ["volume", "체결량", "매매량"],
    "과매수": ["overbought", "RSI 70 이상"],
    "과매도": ["oversold", "RSI 30 이하"],
}


# ═══════════════════════════════════════════════════════════════════════════
# Slang Patterns (for Task4)
# ═══════════════════════════════════════════════════════════════════════════

SLANG_PATTERNS = {
    "떡상": "급등",
    "떡락": "급락",
    "물타기": "추가매수",
}


# ═══════════════════════════════════════════════════════════════════════════
# Helper Functions
# ═══════════════════════════════════════════════════════════════════════════

def match_patterns(text: str, patterns: List[str]) -> List[str]:
    """Extract all matches from text using pattern list"""
    matches = []
    for pattern in patterns:
        found = re.findall(pattern, text)
        matches.extend(found)
    return list(set(matches))


def classify_query_type(query: str) -> str:
    """Classify query into type based on keywords"""
    for qtype, keywords in QUERY_TYPE_KEYWORDS.items():
        if keywords and any(kw in query for kw in keywords):
            return qtype
    return "info"


def detect_signal_type(query: str) -> Optional[str]:
    """Detect technical signal type from query"""
    query_upper = query.upper()
    for signal_type, keywords in TECHNICAL_SIGNAL_KEYWORDS.items():
        for kw in keywords:
            if kw.upper() in query_upper or kw in query:
                return signal_type
    return None


def detect_market(query: str) -> Optional[str]:
    """Detect market type from query"""
    query_upper = query.upper()
    if "코스닥" in query or "KOSDAQ" in query_upper:
        return "KOSDAQ"
    if "코스피" in query or "KOSPI" in query_upper:
        return "KOSPI"
    return None


def detect_comparison(query: str) -> bool:
    """Conservatively detect a query that compares two named entities.

    A bare ``중`` or the syllable ``과`` inside a word such as ``과매수`` must
    not trigger Task 6.  Korean pair connectors are therefore required to be
    followed by whitespace; explicit ``vs`` and comma forms are also allowed.
    """
    pair_connector = bool(
        re.search(
            r'[가-힣A-Za-z0-9]+(?:와|과|이랑|랑|하고)\s+[가-힣A-Za-z0-9]+',
            query,
        )
    )
    explicit_vs = bool(re.search(r'(?<![A-Za-z0-9])vs(?![A-Za-z0-9])', query, re.IGNORECASE))
    comma_pair = bool(re.search(r'[가-힣A-Za-z0-9]+\s*[,，]\s*[가-힣A-Za-z0-9]+', query))

    explicit_intent = "비교" in query or explicit_vs
    comparative_word = r'(?:큰|높은|많은|낮은|작은|커|높아|많아|낮아|작아|크|높|많|낮|작)'
    relative_intent = bool(
        re.search(rf'(?:둘\s*중|\s중\s).*(?:더\s*)?{comparative_word}', query)
        or re.search(rf'(?:누가|어느|어떤).*(?:더\s*)?{comparative_word}', query)
    )
    return (pair_connector or explicit_vs or comma_pair) and (explicit_intent or relative_intent)


def detect_compare_metric(query: str) -> Optional[str]:
    """Detect the metric used by a two-stock comparison.

    ``거래 더 많이 된`` is a common colloquial omission of ``거래량`` and
    should be interpreted as volume, while ``거래일`` must not be.
    """
    if re.search(r'거래(?:가|도|는|를)?\s*(?:더\s*)?(?:많|적)|거래\s*(?:된|됐다)', query):
        return "volume"
    for korean, metric in COMPARE_METRICS.items():
        if korean in query:
            return metric
    return None


# ═══════════════════════════════════════════════════════════════════════════
# Market Average Comparison Patterns (for Task 8)
# ═══════════════════════════════════════════════════════════════════════════

# Market average keywords
MARKET_AVG_KEYWORDS = [
    "시장 평균", "시장평균", "평균보다", "지수 평균", "지수평균",
    "KOSPI 평균", "KOSDAQ 평균", "코스피 평균", "코스닥 평균",
    "시장보다 높", "시장보다 낮", "평균 대비", "평균대비",
]

# Comparison expressions for market average
MARKET_AVG_COMPARE_KEYWORDS = [
    "비교", "비교해", "비교해서", "대조",
    "높은가", "낮은가", "큰가", "작은가", "크냐", "작냐",
    "초과", "미만", "높냐", "낮냐", "높아", "낮아",
    "웃도는가", "밑도는가", "넘는가", "못미치는가",
]

# Task 8: Market Average Comparison
TASK8_KEYWORDS = MARKET_AVG_KEYWORDS


def detect_market_avg_compare(query: str) -> bool:
    """
    Detect if query is asking for market average comparison.

    Examples:
        "2025-06-18에 셀트리온의 등락률이 시장 평균보다 높은가?" -> True
        "삼성전자가 KOSPI 평균보다 높아?" -> True
        "오늘 SK하이닉스 수익률이 평균보다 좋아?" -> True
        "5% 이상 상승한 종목" -> False (조건 검색)
        "20일 평균 대비 20% 이상 급증" -> False (N일 평균은 시장 평균이 아님)
    """
    # Exclude N일 평균 patterns (e.g., "20일 평균", "5일 평균")
    # These are moving average comparisons, not market average comparisons
    import re
    if re.search(r'\d+일\s*평균', query):
        return False

    # Check for market average keywords
    has_market_avg_keyword = any(kw in query for kw in MARKET_AVG_KEYWORDS)

    # Check for comparison expressions
    has_compare_expr = any(kw in query for kw in MARKET_AVG_COMPARE_KEYWORDS)

    # Alternative: check for pattern "평균보다 + 비교" even without explicit comparison keyword
    has_avg_compare_pattern = "평균보다" in query or "평균 대비" in query or "평균대비" in query

    return has_market_avg_keyword and (has_compare_expr or has_avg_compare_pattern)


# ═══════════════════════════════════════════════════════════════════════════
# Filter Token Registry (for drift_detector integration)
# ═══════════════════════════════════════════════════════════════════════════

def extract_filter_tokens_from_all_patterns(query: str) -> List[str]:
    """
    라우터/패턴에서 사용하는 모든 키워드/정규식을 쿼리에서 추출

    drift_detector의 ImportantTokens.filters에 등록하기 위해
    router가 쓰는 패턴/키워드를 한 번에 검사한다.

    Args:
        query: 사용자 쿼리

    Returns:
        순서 유지된 중복 제거 토큰 리스트
    """
    if not query or not query.strip():
        return []

    tokens: List[str] = []

    # 1) FILTER_PATTERNS: 정규식 매칭
    for pattern in FILTER_PATTERNS:
        for match in re.finditer(pattern, query):
            tokens.append(match.group(0))

    # 2) TASK3_KEYWORDS: 기술적 분석 키워드 (대소문자 무시)
    query_lower = query.lower()
    for kw in TASK3_KEYWORDS:
        if kw.lower() in query_lower:
            # 원본 쿼리에서 실제 매칭된 부분 찾기
            idx = query_lower.find(kw.lower())
            if idx >= 0:
                tokens.append(query[idx:idx + len(kw)])

    # 3) TASK6_KEYWORDS: 비교 키워드
    for kw in TASK6_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # ``중`` is intentionally not a global Task 6 routing keyword because it
    # also appears in unrelated phrases such as ``종목 중`` and ``과매수 종목
    # 중``.  It is still an intent-preservation token when it participates in
    # an explicit comparative phrase (``A와 B 중 더 큰`` / ``둘 중``).
    if re.search(r'(?:둘\s*중|\s중\s).*(?:더\s*)?(?:큰|높은|많은|낮은|작은|커|높아|많아|낮아|작아)', query):
        tokens.append("중")

    # 4) TASK7_KEYWORDS: 시장 지수 키워드
    for kw in TASK7_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 5) TASK8_KEYWORDS: 시장 평균 비교 키워드
    for kw in TASK8_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 6) TASK2_PATTERNS: 조건 검색 정규식
    for pattern in TASK2_PATTERNS:
        for match in re.finditer(pattern, query):
            tokens.append(match.group(0))

    # 7) TRADE_ACTION_KEYWORDS: 매수/매도 키워드
    for kw in TRADE_ACTION_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 8) CONDITION_KEYWORDS: 이상/이하/초과/미만
    for kw in CONDITION_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 9) DIRECTION_KEYWORDS: 상승/하락/급등/급락
    for kw in DIRECTION_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 10) CROSS_COUNT_KEYWORDS: 크로스 횟수 관련
    for kw in CROSS_COUNT_KEYWORDS:
        if kw in query:
            tokens.append(kw)

    # 순서 유지 중복 제거
    return list(dict.fromkeys(tokens))

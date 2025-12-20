"""
Task Router for LangGraph workflow
Routes queries to appropriate task executors based on query content

Updated: 2024-12 - Enhanced with query_type from preprocessor
Updated: 2024-12 - Added DEBUG_TRACE support
Updated: 2024-12 - Added LLM-first routing with keyword fallback
"""
import os
import re
import json
from typing import Dict, Any, List, Optional
from .openai_compat import OpenAI, create_openai_client
from dotenv import load_dotenv

from .state import AgentState
from .patterns import (
    TASK5_KEYWORDS, TASK3_KEYWORDS, TASK2_PATTERNS,
    TASK6_KEYWORDS, TASK7_KEYWORDS, TASK8_KEYWORDS, TASK9_KEYWORDS,
    detect_comparison, detect_market_index_query, detect_market_avg_compare,
    detect_unsupported_repository_query,
)
from .trace import get_current_trace
from .logging_config import query_fingerprint, setup_agent_logger

# 환경변수 로드
load_dotenv()

logger = setup_agent_logger(__name__)

# ═══════════════════════════════════════════════════════════════════════════════
# LLM Router Configuration
# ═══════════════════════════════════════════════════════════════════════════════
# 환경변수: ROUTER_LLM_ENABLED=1 (기본값: 0, 비활성화)
# 환경변수: ROUTER_LLM_TIMEOUT=3 (기본값: 3초)
# ═══════════════════════════════════════════════════════════════════════════════

ROUTER_LLM_ENABLED = os.getenv("ROUTER_LLM_ENABLED", "0") == "1"
ROUTER_LLM_TIMEOUT = float(os.getenv("ROUTER_LLM_TIMEOUT", "3"))
ROUTER_LLM_MODEL = os.getenv("ROUTER_LLM_MODEL", "gpt-3.5-turbo")

# 허용된 라우트 목록 (LLM 응답 검증용)
ALLOWED_ROUTES = {
    "route_to_task_1",
    "route_to_task_2",
    "route_to_task_3",
    "route_to_task_4",
    "route_to_task_5",
    "route_to_task_6",
    "route_to_task_7",
    "route_to_task_8",
    "route_to_task_9",
}

# ═══════════════════════════════════════════════════════════════════════════════
# LLM Router Prompts
#
# [개발자 검증 포인트]
# 1. 8개 Task 정의가 tasks.py와 일치하는지 확인
# 2. 예시 쿼리가 실제 라우팅 결과와 일치하는지 확인
# 3. JSON 포맷 검증 로직이 정상 작동하는지 확인
# ═══════════════════════════════════════════════════════════════════════════════

ROUTER_LLM_SYSTEM_PROMPT = """You are a ROUTER LLM (ChatGPT). Your ONLY job is to classify the user query into exactly one route:
- route_to_task_1 .. route_to_task_9
Return JSON only: {"route": "...", "reason": "..."}.
Do NOT answer the user's question. Do NOT generate SQL. Do NOT ask follow-up questions here.
If required info is missing OR the query needs rewrite/clarification, route to Task4.

[AVAILABLE TASKS - MUST MATCH tasks.py]

Task1 (route_to_task_1) = Price Inquiry
- Single stock + single date price lookup, typically "종가/마감가/시가/고가/저가".
- Requires BOTH stock_name and date; if missing -> Task4.

Task2 (route_to_task_2) = Condition-based Search (single-date filter -> list of stocks)
- One target date.
- Find a LIST of stocks matching conditions:
  - 등락률 조건 (N% 이상/이하)
  - 거래량 조건(절대값) 또는 전날대비 거래량 변화율(예: 300% 증가, 3배)
  - 종가/가격 범위 (예: 1만~5만)
  - 복합 조건 (등락률 + 거래량)
- Strong cues: "종목(들) 뽑아줘/찾아줘/보여줘", "이상/이하/넘게/미만", "범위/사이", "전일비/전날대비", "거래량", "등락률", "3배".

Task3 (route_to_task_3) = Technical Analysis (signals/indicators)
- Technical signal/indicator detection:
  - RSI, 과매수/과매도
  - 골든크로스/데드크로스
  - 이평선 크로스/이평 교차 (same intent as golden/dead cross)
  - 기간 내 발생/횟수(카운트) 또는 특정일 신호 종목
- Key boundary: '기술 신호/지표'면 Task3, '가격/거래량/등락률 조건검색'이면 Task2.

Task4 (route_to_task_4) = Ambiguity Resolution / Rewrite / Clarify
Route here when:
- Alias/정식명 치환 필요 (예: "삼전", "NAVER")
- Slang 정규화 필요 (떡상/떡락/물타기 등)
- Missing required info (date or stock_name), especially:
  - price inquiry but missing stock or date
  - conditions without date
- Query should be rewritten before other tasks.

Task5 (route_to_task_5) = Risk Alert (profile/records-based risk)
- 투자 위험/성향/거래내역 기반 경고/진단/알림 요청.

Task6 (route_to_task_6) = Compare Stocks
- Compare TWO stocks by metric:
  거래량/시가총액/종가/등락률 등
- Cues: "A와 B 중", "둘 중", "vs", "비교", "더 큰/높은/많은".

Task7 (route_to_task_7) = Market Index Query
- KOSPI/KOSDAQ 지수 값을 날짜로 조회.
- Cues: "코스피 지수", "코스닥 지수", "KOSPI", "KOSDAQ", "지수는?".

Task8 (route_to_task_8) = Market Average Comparison
- Compare a stock's change rate vs market average on a date.
- Cues: "시장 평균(시장평균)보다", "시장 평균 대비", "평균보다 높은가/낮은가".

Task9 (route_to_task_9) = Market-cap grade filter
- Filter KOSPI/KOSDAQ stocks by KRX grade: 대형주/중형주/소형주.
- Optional top-N limit.

[PRIORITY RULES - APPLY IN ORDER]
P0) If query is market index value -> Task7.
P1) If query is stock change rate vs market average -> Task8.
P2) If query compares two stocks -> Task6.
P3) If query is a market-cap grade list -> Task9.
P4) If query is risk/profile based -> Task5.
P5) If query is technical signals/indicators (RSI, golden/dead, moving average cross, counts) -> Task3.
P6) If query is single-date condition search returning a LIST -> Task2.
P7) If query is single stock + single date price inquiry -> Task1.
P8) Otherwise or ambiguous/missing info/needs rewrite -> Task4.

[TASK2 vs TASK3 HARD BOUNDARY]
- If the main condition is 등락률/거래량/가격범위 -> Task2.
- If the main condition is RSI/골든크로스/데드크로스/이평선 교차/발생 횟수 -> Task3.

[TASK4 vs TASK1 HARD BOUNDARY]
- Price-like query but missing stock or date -> Task4.
- Alias/slang present -> Task4 first.

[OUTPUT FORMAT]
Return only JSON:
{"route":"route_to_task_X","reason":"one sentence explaining why"}"""

ROUTER_LLM_USER_PROMPT_TEMPLATE = """{query}"""

# LRU 캐시용 딕셔너리 (query -> route)
_llm_route_cache: Dict[str, str] = {}
_LLM_CACHE_MAX_SIZE = 256

# OpenAI 클라이언트 (lazy init)
_openai_client: Optional[OpenAI] = None


def _get_openai_client() -> Optional[OpenAI]:
    """OpenAI 클라이언트 lazy initialization"""
    global _openai_client
    if _openai_client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            logger.warning("[LLM Router] OPENAI_API_KEY 없음")
            return None
        _openai_client = create_openai_client(api_key, log=logger)
    return _openai_client


def _llm_route(query: str) -> Optional[str]:
    """
    LLM을 사용하여 쿼리를 Task로 라우팅

    [개발자 검증 포인트]
    1. LRU 캐시 동작 확인 (동일 쿼리 재요청 시 캐시 히트)
    2. JSON 파싱 실패 시 None 반환 확인
    3. 허용되지 않은 route 반환 시 None 반환 확인
    4. 타임아웃 설정 확인 (ROUTER_LLM_TIMEOUT)

    Args:
        query: 사용자 쿼리

    Returns:
        Optional[str]: 라우트 문자열 (예: "route_to_task_2") 또는 None (실패 시)
    """
    # 캐시 확인
    if query in _llm_route_cache:
        logger.debug("[LLM Router] 캐시 히트: %s", query_fingerprint(query))
        return _llm_route_cache[query]

    # 클라이언트 획득
    client = _get_openai_client()
    if client is None:
        return None

    try:
        logger.info("[LLM Router] LLM 호출: %s", query_fingerprint(query))

        response = client.chat.completions.create(
            model=ROUTER_LLM_MODEL,
            messages=[
                {"role": "system", "content": ROUTER_LLM_SYSTEM_PROMPT},
                {"role": "user", "content": ROUTER_LLM_USER_PROMPT_TEMPLATE.format(query=query)}
            ],
            max_tokens=100,
            temperature=0.0,  # 일관된 라우팅을 위해 temperature=0
            timeout=ROUTER_LLM_TIMEOUT,
        )

        content = response.choices[0].message.content.strip()
        logger.debug(f"[LLM Router] LLM 응답: {content}")

        # JSON 파싱
        try:
            result = json.loads(content)
        except json.JSONDecodeError:
            # JSON 형식이 아닌 경우, JSON 부분 추출 시도
            json_match = re.search(r'\{[^}]+\}', content)
            if json_match:
                result = json.loads(json_match.group())
            else:
                logger.warning(f"[LLM Router] JSON 파싱 실패: {content}")
                return None

        # JSON 키: "route" (새 프롬프트) 또는 "task_route" (이전 호환)
        task_route = result.get("route") or result.get("task_route")
        reason = result.get("reason", "")

        # 허용된 라우트인지 검증
        if task_route not in ALLOWED_ROUTES:
            logger.warning(f"[LLM Router] 허용되지 않은 route: {task_route}")
            return None

        logger.info(f"[LLM Router] 라우팅 결정: {task_route} (이유: {reason})")

        # 캐시 저장 (크기 제한)
        if len(_llm_route_cache) >= _LLM_CACHE_MAX_SIZE:
            # 가장 오래된 항목 제거 (FIFO)
            oldest_key = next(iter(_llm_route_cache))
            del _llm_route_cache[oldest_key]
        _llm_route_cache[query] = task_route

        return task_route

    except Exception as e:
        # 모든 예외를 잡아서 None 반환 (fallback으로 진행)
        logger.warning(f"[LLM Router] LLM 호출 실패: {e}")
        return None


def _keyword_fallback(query: str, query_type: str = "") -> Dict[str, Any]:
    """Deterministic routing used by the public ``rule_only`` demo."""
    trace = get_current_trace()
    matched_keywords: List[str] = []
    matched_patterns: List[str] = []

    def finish(route: str, reason: str) -> Dict[str, Any]:
        if trace:
            trace.set_routing(
                task_route=route,
                routing_reason=reason,
                matched_keywords=matched_keywords,
                matched_patterns=matched_patterns,
                query_type_hint=query_type,
            )
        return {"task_route": route, "routing_reason": reason}

    normalized = query.strip()

    # A market-average phrase contains a market name and often the word
    # ``지수``.  It must be checked before the plain index and two-stock rules.
    if detect_market_avg_compare(normalized):
        matched_keywords.extend([kw for kw in TASK8_KEYWORDS if kw in normalized])
        return finish("route_to_task_8", "TASK8_MARKET_AVG_COMPARE")

    if detect_market_index_query(normalized):
        matched_keywords.extend([kw for kw in TASK7_KEYWORDS if kw in normalized])
        return finish("route_to_task_7", "TASK7_INDEX_MATCH")

    unsupported_reason = detect_unsupported_repository_query(normalized)
    if unsupported_reason:
        matched_patterns.append(unsupported_reason)
        return finish("route_to_task_4", f"REPOSITORY_UNDEFINED_{unsupported_reason.upper()}")

    # Technical terms such as ``과매수 종목 중 RSI 70 이상`` contain the
    # syllables ``과`` and ``중`` but are not two-stock comparisons.  The
    # conservative comparison detector handles most cases; checking Task 3
    # first adds a second guard for technical-filter queries.
    task3_matches = [kw for kw in TASK3_KEYWORDS if kw.lower() in normalized.lower()]
    if task3_matches and not detect_comparison(normalized):
        matched_keywords.extend(task3_matches)
        return finish("route_to_task_3", "TASK3_KEYWORD_MATCH")

    if detect_comparison(normalized):
        matched_keywords.extend([kw for kw in TASK6_KEYWORDS if kw in normalized])
        return finish("route_to_task_6", "TASK6_COMPARE_MATCH")

    task9_matches = [kw for kw in TASK9_KEYWORDS if kw in normalized]
    if task9_matches:
        matched_keywords.extend(task9_matches)
        return finish("route_to_task_9", "TASK9_MARKET_CAP_GRADE")

    task5_matches = [kw for kw in TASK5_KEYWORDS if kw in normalized]
    if task5_matches:
        matched_keywords.extend(task5_matches)
        return finish("route_to_task_5", "TASK5_KEYWORD_MATCH")

    for pattern in TASK2_PATTERNS:
        if re.search(pattern, normalized):
            matched_patterns.append(pattern)
            return finish("route_to_task_2", "TASK2_PATTERN_MATCH")

    if query_type == "condition":
        return finish("route_to_task_2", "QUERY_TYPE_HINT")

    # A direct metric lookup belongs to Task 1.  Plain company names, advice,
    # non-financial questions and unstructured text go to Task 4, where a
    # precise supported-scope response is produced instead of an arbitrary
    # price-query fallback.
    price_terms = (
        "종가", "마감가", "시가", "고가", "저가", "거래량", "체결량",
        "등락률", "수익률", "변동률", "주가", "가격",
    )
    if any(term in normalized for term in price_terms):
        return finish("route_to_task_1", "TASK1_METRIC_MATCH")

    return finish("route_to_task_4", "UNSUPPORTED_OR_AMBIGUOUS")


def task_router(state: AgentState) -> Dict[str, Any]:
    """
    Route query to appropriate task executor

    Enhanced Flow (2024-12 LLM-first):
    1. ROUTER_LLM_ENABLED=1 이면 LLM에게 먼저 라우팅 요청
    2. LLM 성공 시 해당 route 사용
    3. LLM 실패/타임아웃/비활성화 시 키워드/패턴 매칭으로 fallback

    [개발자 검증 포인트]
    1. ROUTER_LLM_ENABLED=0 일 때 기존 동작과 동일한지 확인
    2. LLM 호출 실패 시 fallback이 정상 작동하는지 확인
    3. routing_reason에 LLM/FALLBACK 구분이 표시되는지 확인

    Priority (keyword fallback, highest first):
    Task 8 > Task 7 > Task 3 > Task 6 > Task 9 > Task 5 > Task 2 > Task 1 > Task 4
    """
    query = state.get("query", "")
    query_type = state.get("query_type", "")
    trace = get_current_trace()

    # ═══════════════════════════════════════════════════════════
    # Step 1: LLM 라우팅 시도 (ROUTER_LLM_ENABLED=1 일 때만)
    # ═══════════════════════════════════════════════════════════
    if ROUTER_LLM_ENABLED:
        llm_route = _llm_route(query)
        if llm_route:
            result = {
                "task_route": llm_route,
                "routing_reason": "LLM_ROUTE",
            }
            if trace:
                trace.set_routing(
                    task_route=llm_route,
                    routing_reason="LLM_ROUTE",
                    query_type_hint=query_type
                )
            logger.info(f"[Router] LLM 라우팅 성공: {llm_route}")
            return result
        else:
            logger.info("[Router] LLM 라우팅 실패, 키워드 fallback 사용")

    # ═══════════════════════════════════════════════════════════
    # Step 2: 키워드/패턴 기반 fallback
    # ═══════════════════════════════════════════════════════════
    result = _keyword_fallback(query, query_type)

    # LLM이 활성화되었지만 실패한 경우, routing_reason에 FALLBACK 표시
    if ROUTER_LLM_ENABLED:
        result["routing_reason"] = f"FALLBACK_{result['routing_reason']}"

    return result


def should_continue_after_123(state: AgentState) -> str:
    """
    Determine next step after Task 1/2/3 execution
    If SQL fails, route to Task 4 for ambiguity resolution
    """
    generated_answer = str(state.get("generated_answer", "") or "")
    public_result = str(state.get("result", "") or "")

    # A correctly parsed query can legitimately return zero rows.  This is a
    # terminal data-availability outcome, not an ambiguity that Task 4 can fix.
    if state.get("data_status") == "not_found":
        return "END"

    if generated_answer == "SQL 조회 실패":
        # Missing parameters or an empty lookup may benefit from alias rewrite
        # or clarification. Infrastructure failures cannot be fixed by asking
        # the user to rephrase, so preserve the database error and finish.
        clarification_results = (
            "종목명을 명시해주세요.",
            "날짜를 명시해주세요.",
        )
        if public_result in clarification_results:
            return "route_to_task_4"
        return "END"

    if "오류" in generated_answer:
        return "END"

    return "END"


def route_after_clarification(state: AgentState) -> str:
    """
    Determine next step after Task 4 (Ambiguity Resolution)
    - Rewrite success: resubmit to router (max 2 times)
    - Clarify needed: return clarification question
    - Max retries exceeded: force end
    """
    result = state.get("result", "")
    turn_count = state.get("turn_count", 0)

    if result == "__REWRITE_SUCCESS__":
        if turn_count < 2:
            return "resubmit_to_router"
        return "force_end"

    if result == "__CLARIFY__":
        return "END"

    return "END"

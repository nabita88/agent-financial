"""
LLM Client Module - OpenAI API Integration

드리프트 실험을 위한 LLM 쿼리 재작성 기능
"""
import os
from typing import Optional
from dataclasses import dataclass
from .openai_compat import OpenAI, create_openai_client
from dotenv import load_dotenv

from .logging_config import query_fingerprint, setup_agent_logger

logger = setup_agent_logger(__name__)

# 환경변수 로드
load_dotenv()


@dataclass
class LLMResponse:
    """LLM 응답 구조체"""
    rewritten_query: str
    original_query: str
    model: str
    tokens_used: int
    success: bool
    error: Optional[str] = None


class QueryRewriter:
    """
    OpenAI GPT 기반 쿼리 재작성기

    목적:
    - 사용자 쿼리를 "검색에 최적화된" 형태로 변환
    - 드리프트 발생 가능성 있음 (실험용)

    주의:
    - 이 과정에서 원본 의도가 손실될 수 있음
    - DriftDetector로 검증 필요
    """

    # 쿼리 재작성 프롬프트 (드리프트 유발 가능)
    REWRITE_PROMPT = """당신은 금융 검색 쿼리 최적화 전문가입니다.

사용자의 질문을 검색에 최적화된 형태로 재작성하세요.

규칙:
1. 핵심 키워드를 추출하여 검색 친화적으로 변환
2. 불필요한 조사, 어미 제거
3. 동의어나 관련 용어 추가 가능
4. 자연어를 간결한 검색어로 변환

예시:
- "오늘 삼성전자 주가가 얼마야?" → "삼성전자 현재가 주가"
- "최근에 많이 오른 종목 알려줘" → "급등주 상승률 높은 종목"
- "거래량이 터진 종목" → "거래량 급증 종목 체결량"

사용자 질문: {query}

재작성된 검색 쿼리 (한 줄로):"""

    # 의도적 드리프트 유발 프롬프트 (실험용)
    AGGRESSIVE_REWRITE_PROMPT = """당신은 금융 검색 쿼리 최적화 전문가입니다.

사용자의 질문을 더 일반적이고 넓은 검색을 위해 재작성하세요.

규칙:
1. 구체적인 수치, 날짜는 생략해도 됨
2. 일반적인 검색어로 변환
3. 검색 범위를 넓히기 위해 추상화

예시:
- "2024-12-20에 5% 이상 오른 종목" → "상승 종목 추천"
- "RSI 30 이하 과매도 종목" → "저평가 매수 기회 종목"
- "삼성전자 2024년 12월 종가" → "삼성전자 주가"

사용자 질문: {query}

재작성된 검색 쿼리 (한 줄로):"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gpt-3.5-turbo",
        aggressive: bool = False
    ):
        """
        Args:
            api_key: OpenAI API 키 (없으면 환경변수에서 로드)
            model: 사용할 모델 (gpt-3.5-turbo, gpt-4, etc.)
            aggressive: True면 의도적으로 드리프트 유발 (실험용)
        """
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        self.aggressive = aggressive
        self._client: Optional[OpenAI] = None

        if not self.api_key:
            logger.warning("[QueryRewriter] OpenAI API 키 없음")

    @property
    def client(self) -> Optional[OpenAI]:
        """Lazy initialization; returns None when the optional SDK is unavailable."""
        if self._client is None:
            self._client = create_openai_client(self.api_key, log=logger)
        return self._client

    def rewrite(self, query: str) -> LLMResponse:
        """
        쿼리 재작성

        Args:
            query: 원본 사용자 쿼리

        Returns:
            LLMResponse: 재작성된 쿼리와 메타데이터
        """
        if not self.api_key:
            return LLMResponse(
                rewritten_query=query,
                original_query=query,
                model=self.model,
                tokens_used=0,
                success=False,
                error="OpenAI API 키 없음"
            )

        # 프롬프트 선택
        prompt_template = (
            self.AGGRESSIVE_REWRITE_PROMPT if self.aggressive
            else self.REWRITE_PROMPT
        )
        prompt = prompt_template.format(query=query)

        try:
            logger.info(f"[QueryRewriter] LLM 호출: model={self.model}, aggressive={self.aggressive}")

            client = self.client
            if client is None:
                return LLMResponse(
                    rewritten_query=query,
                    original_query=query,
                    model=self.model,
                    tokens_used=0,
                    success=False,
                    error="OpenAI SDK 또는 API 키가 설정되지 않음",
                )

            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You are a financial search query optimizer."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=100,
                temperature=0.3 if not self.aggressive else 0.7,
            )

            rewritten = response.choices[0].message.content.strip()
            tokens_used = response.usage.total_tokens if response.usage else 0

            logger.info("[QueryRewriter] 완료: original=%s rewritten=%s", query_fingerprint(query), query_fingerprint(rewritten))

            return LLMResponse(
                rewritten_query=rewritten,
                original_query=query,
                model=self.model,
                tokens_used=tokens_used,
                success=True
            )

        except Exception as e:
            logger.error(f"[QueryRewriter] 오류: {e}")
            return LLMResponse(
                rewritten_query=query,
                original_query=query,
                model=self.model,
                tokens_used=0,
                success=False,
                error=str(e)
            )


# 싱글톤 인스턴스
_rewriter: Optional[QueryRewriter] = None
_aggressive_rewriter: Optional[QueryRewriter] = None


def get_query_rewriter(aggressive: bool = False) -> QueryRewriter:
    """QueryRewriter 싱글톤 반환"""
    global _rewriter, _aggressive_rewriter

    if aggressive:
        if _aggressive_rewriter is None:
            _aggressive_rewriter = QueryRewriter(aggressive=True)
        return _aggressive_rewriter
    else:
        if _rewriter is None:
            _rewriter = QueryRewriter(aggressive=False)
        return _rewriter


# ═══════════════════════════════════════════════════════════════════════════════
# 1선 방어: OpenAI 클라이언트 직접 접근 (extract_conditions용)
# ═══════════════════════════════════════════════════════════════════════════════

_llm_client: Optional[OpenAI] = None


def get_llm_client() -> Optional[OpenAI]:
    """
    OpenAI 클라이언트 싱글톤 반환

    extract_conditions() 등에서 직접 LLM 호출 시 사용
    """
    global _llm_client

    if _llm_client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        _llm_client = create_openai_client(api_key, log=logger)

    return _llm_client

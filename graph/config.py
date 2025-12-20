"""
Hybrid Architecture Configuration Module

프로젝트 환경변수 기반 중앙 집중식 설정:
- Rule-first, LLM-fallback 핵심 원칙
- 환경변수 기반 동적 설정
"""
import os
from enum import Enum
from dataclasses import dataclass
from typing import Optional


class AgentMode(str, Enum):
    """에이전트 동작 모드"""
    RULE_ONLY = "rule_only"      # 규칙만 사용
    HYBRID = "hybrid"            # 규칙 우선, LLM 폴백 (기본값)
    LLM_FIRST = "llm_first"      # LLM 우선


@dataclass(frozen=True)
class HybridConfig:
    """
    Hybrid Architecture 설정

    환경변수:
        AGENT_MODE: rule_only | hybrid | llm_first
        LLM_CONFIDENCE_THRESHOLD: LLM 신뢰도 임계치 (기본 0.7)
        DRIFT_SIMILARITY_THRESHOLD: 드리프트 유사도 임계치 (기본 0.7)
        DRIFT_SIMILARITY_HARD_CUTOFF: 유사도 하드 컷오프 (기본 0.30)
        DRIFT_TOKEN_ONLY_MODE: True면 토큰 드리프트만 판정 (유사도는 로그만)

    Self-Debugging 설정:
        SQL_SELF_DEBUG_ENABLED: Self-debugging 활성화 (기본 True)
        SQL_SELF_DEBUG_MAX_RETRIES: 최대 재시도 횟수 (기본 2)
        SQL_SELF_DEBUG_MODEL: 사용 모델 (기본 gpt-4o-mini)

    Execution Validation 설정 (services.execution_validator가 env에서 직접 로드):
        EXECUTION_VALIDATION_ENABLED: 실행 결과 검증 활성화 (기본 True)
        NULL_RATIO_THRESHOLD: NULL 비율 경고 임계치 (기본 0.5)

    Self-Consistency 설정:
        SELF_CONSISTENCY_ENABLED: Self-consistency 투표 활성화 (기본 False)
        SELF_CONSISTENCY_N_CANDIDATES: 후보 SQL 개수 (기본 8)
        SELF_CONSISTENCY_TEMPERATURE: 생성 temperature (기본 0.8)
        SELF_CONSISTENCY_MIN_AGREEMENT: 최소 동의 개수 (기본 2)

    Schema Linking 설정 (graph.schema_linker가 env에서 직접 로드):
        SCHEMA_LINKING_ENABLED: 양방향 스키마 링킹 활성화 (기본 True)

    Semantic Alignment 설정:
        SEMANTIC_ALIGNMENT_ENABLED: 의미적 정합성 검사 활성화 (기본 True)
        SEMANTIC_ALIGNMENT_THRESHOLD: 정합성 임계치 (기본 0.5)
    """
    agent_mode: AgentMode
    llm_confidence_threshold: float
    drift_similarity_threshold: float
    # P2: 유사도 정책 설정
    drift_similarity_hard_cutoff: float  # 극단적으로 낮을 때만 drift 판정
    drift_token_only_mode: bool  # True면 유사도는 로그만, 토큰 드리프트만 판정
    # Self-Debugging 설정 (세부 파라미터는 graph.sql_debugger가 env에서 직접 로드)
    sql_self_debug_enabled: bool  # SQL 오류 시 LLM 자동 수정 활성화
    # Self-Consistency 설정 (세부 파라미터는 graph.self_consistency_voter가 env에서 직접 로드)
    self_consistency_enabled: bool  # Self-consistency 투표 활성화
    # Semantic Alignment 설정
    semantic_alignment_enabled: bool  # 의미적 정합성 검사 활성화
    semantic_alignment_threshold: float  # 정합성 임계치

    @classmethod
    def from_env(cls) -> "HybridConfig":
        """환경변수에서 설정 로드"""
        mode_str = os.getenv("AGENT_MODE", "rule_only").lower()
        try:
            agent_mode = AgentMode(mode_str)
        except ValueError:
            agent_mode = AgentMode.HYBRID

        return cls(
            agent_mode=agent_mode,
            llm_confidence_threshold=float(
                os.getenv("LLM_CONFIDENCE_THRESHOLD", "0.7")
            ),
            drift_similarity_threshold=float(
                os.getenv("DRIFT_SIMILARITY_THRESHOLD", "0.7")
            ),
            # P2: 유사도 정책 설정
            drift_similarity_hard_cutoff=float(
                os.getenv("DRIFT_SIMILARITY_HARD_CUTOFF", "0.30")
            ),
            drift_token_only_mode=os.getenv(
                "DRIFT_TOKEN_ONLY_MODE", "0"
            ).lower() in ("1", "true", "yes"),
            # Self-Debugging 설정
            sql_self_debug_enabled=os.getenv(
                "SQL_SELF_DEBUG_ENABLED", "0"
            ).lower() in ("1", "true", "yes"),
            # Self-Consistency 설정
            self_consistency_enabled=os.getenv(
                "SELF_CONSISTENCY_ENABLED", "0"
            ).lower() in ("1", "true", "yes"),
            # Semantic Alignment 설정
            semantic_alignment_enabled=os.getenv(
                "SEMANTIC_ALIGNMENT_ENABLED", "1"
            ).lower() in ("1", "true", "yes"),
            semantic_alignment_threshold=float(
                os.getenv("SEMANTIC_ALIGNMENT_THRESHOLD", "0.5")
            ),
        )

    def should_use_llm(self) -> bool:
        """LLM 사용 여부"""
        return self.agent_mode in (AgentMode.HYBRID, AgentMode.LLM_FIRST)

    def is_llm_first(self) -> bool:
        """LLM 우선 모드 여부"""
        return self.agent_mode == AgentMode.LLM_FIRST


# 싱글톤 인스턴스
_config: Optional[HybridConfig] = None


def get_config() -> HybridConfig:
    """설정 싱글톤 반환"""
    global _config
    if _config is None:
        _config = HybridConfig.from_env()
    return _config


def reload_config() -> HybridConfig:
    """설정 리로드 (테스트용)"""
    global _config
    _config = HybridConfig.from_env()
    return _config

"""
Logging configuration for graph agents

Safe-mode logging:
- No user query content in logs
- No sensitive information (API keys, passwords)
- Structured log format for monitoring
"""
import hashlib
import logging
from typing import Optional


def query_fingerprint(query: str) -> str:
    """Return a non-reversible short identifier for log correlation."""
    normalized = str(query or "").strip().encode("utf-8")
    digest = hashlib.sha256(normalized).hexdigest()[:12]
    return f"sha256:{digest}/len:{len(normalized)}"


def setup_agent_logger(
    name: str = "graph.agents",
    level: int = logging.INFO,
    format_string: Optional[str] = None
) -> logging.Logger:
    """
    에이전트용 로거 설정

    Args:
        name: 로거 이름
        level: 로그 레벨 (기본: INFO)
        format_string: 커스텀 포맷 (선택)

    Returns:
        설정된 Logger 인스턴스
    """
    logger = logging.getLogger(name)

    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            format_string or "[%(asctime)s] %(levelname)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    logger.setLevel(level)
    # The application root logger already has its own handler.  Prevent each
    # agent event from being emitted twice through propagation.
    logger.propagate = False
    return logger


# 기본 로거 인스턴스
agent_logger = setup_agent_logger()

"""Optional OpenAI SDK compatibility layer.

The application can run in deterministic/rule-only mode without importing the
OpenAI SDK. Features that actually call OpenAI remain available when the SDK
and ``OPENAI_API_KEY`` are configured.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Type

logger = logging.getLogger(__name__)


class OpenAIDependencyError(RuntimeError):
    """Raised when an OpenAI-backed feature is used without the SDK."""


try:  # The repository is intentionally runnable without this optional SDK.
    from openai import OpenAI as _OpenAI  # type: ignore
except (ImportError, AttributeError):  # pragma: no cover - environment dependent
    _OpenAI = None

OPENAI_AVAILABLE = _OpenAI is not None


class _MissingOpenAI:
    """Type-compatible placeholder used only for annotations and clear errors."""

    def __init__(self, *_: Any, **__: Any) -> None:
        raise OpenAIDependencyError(
            "OpenAI SDK is not installed. Run `pip install -r requirements.txt` "
            "or keep OpenAI-backed features disabled."
        )


OpenAI: Type[Any] = _OpenAI or _MissingOpenAI


def create_openai_client(
    api_key: Optional[str],
    *,
    log: Optional[logging.Logger] = None,
) -> Optional[Any]:
    """Create an OpenAI client or return ``None`` when it is unavailable.

    No network call is made here. This function only validates the local SDK
    and key configuration, so callers can fall back to deterministic logic.
    """
    target_logger = log or logger
    if not api_key:
        target_logger.info("OpenAI feature disabled: OPENAI_API_KEY is empty")
        return None
    if not OPENAI_AVAILABLE:
        target_logger.warning(
            "OpenAI feature disabled: the `openai` package is not installed"
        )
        return None
    try:
        return OpenAI(api_key=api_key)
    except Exception as exc:  # Defensive: malformed local configuration.
        target_logger.warning("OpenAI client initialization failed: %s", exc)
        return None

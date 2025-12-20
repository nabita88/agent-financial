"""Application clock helpers for deterministic relative-date parsing.

The service is primarily Korean-language, so relative expressions such as
"오늘", "어제", and "그제" should not depend on the host machine's timezone.
``APP_TIMEZONE`` defaults to ``Asia/Seoul``.  If the host lacks IANA timezone
files (common on a minimal Windows Python install), a fixed UTC+09:00 fallback
keeps Korean dates correct without an extra runtime dependency.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Seoul"
KOREA_STANDARD_TIME = timezone(timedelta(hours=9), name="KST")


def get_application_timezone():
    """Return the configured timezone, falling back safely to KST."""
    timezone_name = os.getenv("APP_TIMEZONE", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        return KOREA_STANDARD_TIME


def get_application_today() -> date:
    """Return today's date in the application timezone."""
    return datetime.now(get_application_timezone()).date()

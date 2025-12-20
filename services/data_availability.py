"""Consistent user-facing responses for unavailable market-data dates."""
from __future__ import annotations

from typing import Any, Dict, Optional


def build_no_data_message(
    *,
    requested_date: str,
    latest_available_date: Optional[str],
    subject: Optional[str] = None,
) -> str:
    """Build a factual no-data message without treating the query as ambiguous."""
    if subject:
        message = f"{subject}의 {requested_date} 데이터가 없습니다."
    else:
        message = f"{requested_date} 데이터가 없습니다."

    if latest_available_date:
        message += f" 현재 제공되는 최신 데이터는 {latest_available_date}입니다."
    return message


def build_no_data_state(
    *,
    requested_date: str,
    latest_available_date: Optional[str],
    subject: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a graph state that is terminal and explicitly classified as no-data."""
    message = build_no_data_message(
        requested_date=requested_date,
        latest_available_date=latest_available_date,
        subject=subject,
    )
    state: Dict[str, Any] = {
        "generated_answer": message,
        "result": message,
        "description": message,
        "data_status": "not_found",
        "requested_date": requested_date,
        "latest_available_date": latest_available_date,
    }
    if extra:
        state.update(extra)
    return state

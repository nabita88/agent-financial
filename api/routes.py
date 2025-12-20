"""FastAPI routes for the Finance Query System."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from database.connection import check_db_connection
from graph.builder import run_query
from graph.router import task_router
from graph.state import AgentState
from models import FinanceQARequest, FinanceQAResponse, QueryType, SearchDebugInfo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/finance", tags=["finance"])

_INTERNAL_MARKERS = (
    "__CLARIFY__",
    "__REWRITE_SUCCESS__",
    "__FORCE_END__",
    "__SQL_FAILED__",
)
_CONTROL_RESULTS = set(_INTERNAL_MARKERS) | {"END", "__END__"}


def _sanitize_answer(value: Any) -> str:
    """Remove internal workflow control markers from a public API answer."""
    text = str(value or "").strip()
    for marker in _INTERNAL_MARKERS:
        text = text.replace(marker, "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or "응답을 생성할 수 없습니다."


@router.post("/qa", response_model=FinanceQAResponse)
async def finance_qa(
    request: FinanceQARequest,
    x_agent_trace: str | None = Header(default=None, alias="X-Agent-Trace"),
) -> FinanceQAResponse:
    """Run the complete writer → router → task workflow."""
    try:
        workflow_kwargs: dict[str, Any] = {}
        if request.my_data is not None:
            workflow_kwargs["my_data"] = request.my_data.model_dump()
        if request.transaction_records:
            workflow_kwargs["transaction_records"] = [
                record.model_dump() for record in request.transaction_records
            ]

        result = await run_in_threadpool(
            run_query,
            request.original_query,
            None,
            x_agent_trace == "1",
            **workflow_kwargs,
        )
        if not isinstance(result, dict):
            raise RuntimeError("workflow returned an invalid state")

        task_route = str(result.get("task_route") or "route_to_task_4")
        raw_answer = result.get("result")
        if raw_answer in (None, "") or str(raw_answer).strip() in _CONTROL_RESULTS:
            raw_answer = result.get("generated_answer")

        return FinanceQAResponse(
            answer=_sanitize_answer(raw_answer),
            original_query=request.original_query,
            agent_query=result.get("agent_query") or result.get("rewritten_query"),
            query_type=_map_task_to_query_type(task_route),
            task_route=task_route,
            routing_reason=result.get("routing_reason"),
            used_agent_query=bool(result.get("used_agent_query", False)),
            drift_detected=bool(result.get("drift_detected", False)),
            drift_reasons=result.get("drift_reasons"),
            search_debug_info=SearchDebugInfo(
                user_docs_count=int(result.get("user_docs_count", 0) or 0),
                agent_docs_count=int(result.get("agent_docs_count", 0) or 0),
                merged_docs_count=int(result.get("merged_docs_count", 0) or 0),
            ),
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Finance QA workflow failed")
        # Do not expose SQL, credentials, hostnames, or stack details to clients.
        raise HTTPException(
            status_code=500,
            detail="요청 처리 중 오류가 발생했습니다. 서버 로그를 확인해 주세요.",
        )


@router.post("/classify")
async def classify_query(request: FinanceQARequest) -> dict[str, Any]:
    """Classify a query without running SQL or requiring a database."""
    initial_state: AgentState = {"query": request.original_query}
    route_result = task_router(initial_state)
    task_route = str(route_result.get("task_route") or "route_to_task_4")
    return {
        "original_query": request.original_query,
        "task_route": task_route,
        "query_type": _map_task_to_query_type(task_route),
        "routing_reason": route_result.get("routing_reason"),
    }


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Liveness endpoint; intentionally does not require the database."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": "Finance Query System",
    }


@router.get("/ready")
async def readiness_check():
    """Readiness endpoint that verifies the configured database."""
    connected, error = await run_in_threadpool(check_db_connection)
    payload = {
        "status": "ready" if connected else "not_ready",
        "database": "connected" if connected else "unavailable",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if error:
        payload["reason"] = error
    if not connected:
        return JSONResponse(status_code=503, content=payload)
    return payload


def _map_task_to_query_type(task_route: str) -> QueryType:
    mapping = {
        "route_to_task_1": QueryType.MARKET_DATA,
        "route_to_task_2": QueryType.FUNDAMENTAL,
        "route_to_task_3": QueryType.MACRO,
        "route_to_task_4": QueryType.PRODUCT_INFO,
        "route_to_task_5": QueryType.NAVIGATION,
        "route_to_task_6": QueryType.MARKET_DATA,
        "route_to_task_7": QueryType.MACRO,
        "route_to_task_8": QueryType.MACRO,
        "route_to_task_9": QueryType.FUNDAMENTAL,
    }
    return mapping.get(task_route, QueryType.PRODUCT_INFO)

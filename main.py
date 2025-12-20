"""Finance Query System FastAPI application."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routes import router as finance_router

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def _cors_origins() -> list[str]:
    raw = os.getenv(
        "CORS_ALLOWED_ORIGINS",
        (
            "http://localhost,http://localhost:80,"
            "http://localhost:3000,http://127.0.0.1:3000,"
            "http://localhost:4173,http://127.0.0.1:4173,"
            "http://localhost:5173,http://127.0.0.1:5173"
        ),
    )
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or ["http://localhost:5173"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Starting Finance Query System")
    yield
    logger.info("Shutting down Finance Query System")


app = FastAPI(
    title="Finance Query System",
    description=(
        "금융 자연어 질의를 Writer/Checker, 라우터, 전용 Task 실행기를 통해 "
        "검증 가능한 데이터 조회로 변환하는 API"
    ),
    version="1.1.0",
    lifespan=lifespan,
)

cors_origins = _cors_origins()
allow_all_origins = "*" in cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if allow_all_origins else cors_origins,
    # Browsers reject credentialed CORS with a wildcard origin.
    allow_credentials=not allow_all_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Agent-Trace"],
)

app.include_router(finance_router)


@app.get("/")
async def root():
    return {
        "message": "Finance Query System API",
        "version": "1.1.0",
        "docs": "/docs",
        "endpoints": {
            "qa": "/api/finance/qa",
            "classify": "/api/finance/classify",
            "health": "/api/finance/health",
            "ready": "/api/finance/ready",
        },
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "0") == "1",
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
    )

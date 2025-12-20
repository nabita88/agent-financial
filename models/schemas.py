"""
Pydantic models for Finance Query System
"""
from typing import Optional, List, Dict, Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from enum import Enum


class QueryType(str, Enum):
    MARKET_DATA = "market_data"
    FUNDAMENTAL = "fundamental"
    MACRO = "macro"
    PRODUCT_INFO = "product_info"
    NAVIGATION = "navigation"


class TaskType(str, Enum):
    PRICE_INQUIRY = "PRICE_INQUIRY"
    MARKET_STATISTICS = "MARKET_STATISTICS"
    RANKING = "RANKING"
    COMPARISON = "COMPARISON"


class ConditionType(str, Enum):
    PRICE_CHANGE = "price_change"
    VOLUME_CHANGE = "volume_change"
    CLOSE_PRICE = "close_price"


class SignalType(str, Enum):
    RSI_OVERBOUGHT = "RSI_OVERBOUGHT"
    RSI_OVERSOLD = "RSI_OVERSOLD"
    GOLDEN_CROSS = "GOLDEN_CROSS"
    DEAD_CROSS = "DEAD_CROSS"


class MarketType(str, Enum):
    KOSPI = "KOSPI"
    KOSDAQ = "KOSDAQ"


# Request/Response Models
class InvestorProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    """Optional personalization input used by Task 5 risk analysis."""

    age: int = Field(default=30, ge=18, le=120)
    investment_profile: Literal["안정형", "위험중립형", "공격투자형"] = "위험중립형"


class TransactionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    """Minimal transaction aggregate used by the risk-pattern demonstration."""

    amount: float = Field(..., ge=0)
    risk_level: Literal["low", "medium", "high"] = "medium"


class FinanceQARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(default="anonymous", min_length=1, max_length=128, description="사용자 ID")
    original_query: str = Field(..., min_length=1, max_length=2000, description="사용자 원본 질의")
    locale: Optional[Literal["ko-KR", "en-US"]] = "ko-KR"
    session_id: Optional[str] = Field(default=None, max_length=128)
    my_data: Optional[InvestorProfile] = None
    transaction_records: List[TransactionRecord] = Field(default_factory=list, max_length=1000)

    @field_validator("user_id", "original_query", "session_id", mode="before")
    @classmethod
    def strip_text_fields(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value


class SearchDebugInfo(BaseModel):
    user_docs_count: int = 0
    agent_docs_count: int = 0
    merged_docs_count: int = 0


class FinanceQAResponse(BaseModel):
    answer: str
    original_query: str
    agent_query: Optional[str] = None
    query_type: QueryType
    task_route: str
    routing_reason: Optional[str] = None
    used_agent_query: bool = False
    drift_detected: bool = False
    drift_reasons: Optional[List[str]] = None
    search_debug_info: Optional[SearchDebugInfo] = None


# Search API Models
class PeriodFilter(BaseModel):
    from_date: Optional[str] = Field(None, alias="from")
    to_date: Optional[str] = Field(None, alias="to")


class SearchFilters(BaseModel):
    country: Optional[str] = None
    asset_class: Optional[Literal["equity", "bond", "fx", "derivative", "fund", "etc"]] = None
    currency: Optional[str] = None
    listed_only: Optional[bool] = None
    period: Optional[PeriodFilter] = None
    market: Optional[MarketType] = None


class SearchApiRequest(BaseModel):
    original_query: str
    agent_query: str
    domain: Literal["finance"] = "finance"
    query_type: QueryType
    filters: Optional[SearchFilters] = None
    page: int = 1
    page_size: int = 20


class SearchDocument(BaseModel):
    id: str
    title: str
    snippet: str
    content_url: Optional[str] = None
    score: float
    source: Literal["internal", "external", "market_data", "research", "news"]
    metadata: Optional[Dict[str, Any]] = None


class SearchApiResponse(BaseModel):
    docs: List[SearchDocument]


# Token Models for Drift Detection
class ImportantTokens(BaseModel):
    numbers: List[str] = Field(default_factory=list, description="연도, 금액, 비율")
    date_expressions: List[str] = Field(default_factory=list, description="날짜 표현")
    named_entities: List[str] = Field(default_factory=list, description="회사명, 티커, 국가")
    filters: List[str] = Field(default_factory=list, description="필터 표현")


class DriftCheckResult(BaseModel):
    is_drift: bool
    reasons: List[str] = Field(default_factory=list)
    missing_tokens: Optional[ImportantTokens] = None
    similarity_score: Optional[float] = None


class CheckerResult(BaseModel):
    judgement: Literal["OK", "NOT_OK"]
    reasons: List[str] = Field(default_factory=list)
    fixed_agent_query: Optional[str] = None


# LLM Plan Models
class Task2Condition(BaseModel):
    type: ConditionType
    operator: Literal[">=", "<=", ">", "<", "=="]
    value: float
    compare_previous: bool = False


class LLMPlan(BaseModel):
    task_type: Optional[TaskType] = None
    stock_name: Optional[str] = None
    stock_code: Optional[int] = None
    target_date: Optional[str] = None
    conditions: Optional[List[Task2Condition]] = None
    signal_type: Optional[SignalType] = None
    market: Optional[MarketType] = None
    limit: Optional[int] = None


# Query Log Model
class QueryLog(BaseModel):
    timestamp: str
    user_id: str
    session_id: Optional[str] = None
    original_query: str
    agent_query: Optional[str] = None
    query_type: QueryType
    drift_detected: bool = False
    drift_reasons: Optional[List[str]] = None
    similarity_score: Optional[float] = None
    used_agent_query: bool = False
    search_stats: SearchDebugInfo
    user_edited_agent_query: Optional[bool] = None
    user_final_query: Optional[str] = None

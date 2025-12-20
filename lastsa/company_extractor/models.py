from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional


@dataclass
class CompanyInfo:
    """
    개별 기업 상세 정보
    
    예시:
        info = CompanyInfo(
            name="삼성전자",
            stock_code="005930",
            corp_code="00126380",
            sector="전자",
            market="KOSPI"
        )
        print(f"{info.name} ({info.stock_code})")  # 삼성전자 (005930)
    """
    name: str
    stock_code: Optional[str] = None
    corp_code: Optional[str] = None
    sector: Optional[str] = None
    market: Optional[str] = None


@dataclass
class ExtractionResult:
    """
    기업명 추출 결과
    
    예시:
        result = extractor.extract_companies("삼성전자와 LG전자")
        
        # companies: ["삼성전자", "LG전자"]
        # confidence_scores: {"삼성전자": 0.95, "LG전자": 0.92}
        # extraction_methods: {
        #     "삼성전자": ["pattern_matching", "hyperclova_x"],
        #     "LG전자": ["pattern_matching"]
        # }
        # company_details: {
        #     "삼성전자": CompanyInfo(name="삼성전자", stock_code="005930", ...),
        #     "LG전자": CompanyInfo(name="LG전자", stock_code="066570", ...)
        # }
    """
    companies: List[str]
    confidence_scores: Dict[str, float]
    extraction_methods: Dict[str, List[str]]
    validation_status: Dict[str, str]
    metadata: Dict[str, Any] = field(default_factory=dict)
    # 추가: 기업별 상세 정보
    company_details: Dict[str, CompanyInfo] = field(default_factory=dict)


@dataclass
class ValidationResult:
    is_valid: bool
    confidence: float
    validation_methods: List[str]
    suggestions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

"""
Stock Filter Service - SPAC/ETF/Fund/REIT Exclusion

비일반 종목 필터링 서비스 (Category C(P5))

필터 기준:
1. stock_peer_groups (SSOT)의 sector/peer_group 우선
2. stock_name 규칙 보조 (SPAC, ETF, ETN, 리츠, 인버스, 레버리지 등)

원칙:
- Repository는 thin 유지 (DB Access만)
- 필터링 로직은 서비스 레이어에서 수행
- 기본값은 필터 ON (비일반 종목 제외)
"""
import re
from typing import List, Dict, Any, Optional, Set
from dataclasses import dataclass, field


@dataclass
class FilterResult:
    """필터링 결과"""
    filtered: List[Dict[str, Any]]  # 필터 통과 종목
    excluded: List[Dict[str, Any]]  # 제외된 종목
    excluded_count: int = 0
    excluded_reasons: Dict[str, int] = field(default_factory=dict)


class StockTypeFilter:
    """
    비일반 종목 필터링 서비스

    필터 대상:
    - SPAC (기업인수목적회사)
    - ETF (상장지수펀드)
    - ETN (상장지수증권)
    - 리츠 (부동산투자신탁)
    - 펀드
    - 인버스/레버리지 상품

    Usage:
        filter = StockTypeFilter()
        result = filter.filter_stocks(stocks, exclude_special=True)
        filtered_stocks = result.filtered
    """

    # =========================================================================
    # 1. sector/peer_group 기반 제외 대상 (SSOT 우선)
    # =========================================================================

    # 제외 대상 sector 패턴
    EXCLUDED_SECTORS: Set[str] = {
        "SPAC",
        "기업인수목적회사",
        "투자회사",
        "ETF",
        "ETN",
        "리츠",
        "부동산투자신탁",
        "인프라펀드",
    }

    # 제외 대상 peer_group 패턴
    EXCLUDED_PEER_GROUPS: Set[str] = {
        "SPAC",
        "ETF",
        "ETN",
        "REIT",
        "리츠",
        "펀드",
        "인버스",
        "레버리지",
    }

    # =========================================================================
    # 2. stock_name 규칙 기반 제외 (보조)
    # =========================================================================

    # 정확히 포함되면 제외
    EXCLUDED_NAME_KEYWORDS: List[str] = [
        # SPAC
        "스팩",
        "SPAC",
        "기업인수목적",

        # ETF/ETN
        "ETF",
        "ETN",

        # 리츠/펀드
        "리츠",
        "REIT",
        "인프라펀드",

        # 레버리지/인버스
        "레버리지",
        "인버스",
        "2X",
        "곱버스",

        # 기타 파생상품
        "선물",
        "옵션",
    ]

    # 정규식 패턴 (더 정밀한 매칭)
    EXCLUDED_NAME_PATTERNS: List[str] = [
        r"제\d+호스팩",          # 제1호스팩, 제2호스팩 등
        r"\d+호$",              # 1호, 2호 (SPAC 번호)
        r"(?:TIGER|KODEX|KOSEF|KINDEX|ARIRANG|HANARO|KBSTAR|SOL)\s",  # ETF 브랜드
        r"(?:TRUE|FOCUS|TIMEFOLIO|ACE|WOORI|미래에셋)\s*(?:ETF|펀드)",
    ]

    def __init__(self, exclude_by_default: bool = True):
        """
        Args:
            exclude_by_default: 기본적으로 비일반 종목 제외 여부 (기본: True)
        """
        self.exclude_by_default = exclude_by_default

        # 정규식 패턴 컴파일 (성능)
        self._compiled_patterns = [
            re.compile(pattern, re.IGNORECASE)
            for pattern in self.EXCLUDED_NAME_PATTERNS
        ]

    def is_special_stock(self, stock: Dict[str, Any]) -> Optional[str]:
        """
        비일반 종목 여부 판단

        Args:
            stock: 종목 데이터 dict (stock_name, sector, peer_group 포함)

        Returns:
            제외 사유 문자열 (일반 종목이면 None)
        """
        stock_name = stock.get("stock_name", "")
        sector = stock.get("sector", "")
        peer_group = stock.get("peer_group", "")

        # 1. sector 기반 체크 (SSOT 우선)
        if sector:
            sector_upper = sector.upper()
            for excluded in self.EXCLUDED_SECTORS:
                if excluded.upper() in sector_upper:
                    return f"sector:{sector}"

        # 2. peer_group 기반 체크
        if peer_group:
            peer_upper = peer_group.upper()
            for excluded in self.EXCLUDED_PEER_GROUPS:
                if excluded.upper() in peer_upper:
                    return f"peer_group:{peer_group}"

        # 3. stock_name 키워드 체크 (보조)
        if stock_name:
            name_upper = stock_name.upper()
            for keyword in self.EXCLUDED_NAME_KEYWORDS:
                if keyword.upper() in name_upper:
                    return f"name_keyword:{keyword}"

            # 4. stock_name 정규식 패턴 체크
            for pattern in self._compiled_patterns:
                if pattern.search(stock_name):
                    return f"name_pattern:{pattern.pattern}"

        return None

    def filter_stocks(
        self,
        stocks: List[Dict[str, Any]],
        exclude_special: Optional[bool] = None
    ) -> FilterResult:
        """
        종목 리스트에서 비일반 종목 필터링

        Args:
            stocks: 종목 리스트
            exclude_special: True=비일반 제외, False=전체 반환, None=기본값 사용

        Returns:
            FilterResult: 필터링 결과
        """
        # 필터 ON/OFF 결정
        should_exclude = exclude_special if exclude_special is not None else self.exclude_by_default

        if not should_exclude:
            # 필터 OFF: 전체 반환
            return FilterResult(
                filtered=stocks,
                excluded=[],
                excluded_count=0,
                excluded_reasons={}
            )

        filtered = []
        excluded = []
        excluded_reasons: Dict[str, int] = {}

        for stock in stocks:
            reason = self.is_special_stock(stock)

            if reason:
                excluded.append(stock)
                # 사유별 카운트
                reason_type = reason.split(":")[0]
                excluded_reasons[reason_type] = excluded_reasons.get(reason_type, 0) + 1
            else:
                filtered.append(stock)

        return FilterResult(
            filtered=filtered,
            excluded=excluded,
            excluded_count=len(excluded),
            excluded_reasons=excluded_reasons
        )

    def filter_stock_names(
        self,
        stock_names: List[str],
        exclude_special: Optional[bool] = None
    ) -> List[str]:
        """
        종목명 리스트에서 비일반 종목 필터링 (간편 버전)

        Args:
            stock_names: 종목명 리스트
            exclude_special: 필터 ON/OFF

        Returns:
            필터링된 종목명 리스트
        """
        should_exclude = exclude_special if exclude_special is not None else self.exclude_by_default

        if not should_exclude:
            return stock_names

        filtered = []
        for name in stock_names:
            reason = self.is_special_stock({"stock_name": name})
            if not reason:
                filtered.append(name)

        return filtered


# 글로벌 필터 인스턴스 (기본값: 비일반 종목 제외)
_default_filter: Optional[StockTypeFilter] = None


def get_stock_filter(exclude_by_default: bool = True) -> StockTypeFilter:
    """StockTypeFilter 싱글톤 팩토리"""
    global _default_filter
    if _default_filter is None:
        _default_filter = StockTypeFilter(exclude_by_default=exclude_by_default)
    return _default_filter


def filter_special_stocks(
    stocks: List[Dict[str, Any]],
    exclude_special: bool = True
) -> List[Dict[str, Any]]:
    """
    비일반 종목 필터링 편의 함수

    Args:
        stocks: 종목 리스트
        exclude_special: 비일반 종목 제외 여부 (기본: True)

    Returns:
        필터링된 종목 리스트
    """
    filter_instance = get_stock_filter()
    result = filter_instance.filter_stocks(stocks, exclude_special=exclude_special)
    return result.filtered

"""
Query Parser for extracting structured information from natural language queries
"""
import re
from typing import Dict, Any, Optional, List, Tuple

from lastsa.company_extractor import FinalCompanyExtractor
from lastsa.company_extractor.modules.aliases import (
    alias_occurs_in_text,
    find_alias_occurrences,
)
from .company_resolver import get_company_extractor, get_sorted_alias_items
from .time_context import get_application_today
from .date_parsing import parse_date_expression, parse_date_range_expression
from .patterns import (
    detect_signal_type,
    detect_market,
    detect_comparison,
    detect_compare_metric,
    detect_cross_count_query,
    detect_integrated_cross,
    detect_market_index_query,
    extract_index_query_info,
    _normalize_cross_keywords,
)


class QueryParser:
    """Parse natural language queries into structured format"""

    @property
    def company_extractor(self) -> FinalCompanyExtractor:
        """Return the process-wide immutable company resolver."""
        return get_company_extractor()

    def parse_date(self, query: str) -> Optional[str]:
        """Extract and calendar-validate one date from a query.

        Invalid dates never raise an exception. Use :meth:`parse_date_error`
        when the caller needs to distinguish an invalid date from a missing
        date.
        """
        return parse_date_expression(query, today=get_application_today()).value

    def parse_date_error(self, query: str) -> Optional[str]:
        """Return a user-facing validation message for an invalid date."""
        today = get_application_today()
        range_result = parse_date_range_expression(query, today=today)
        if range_result.error:
            return range_result.error
        return parse_date_expression(query, today=today).error

    def parse_price_metric(self, query: str) -> str:
        """Return the requested single-stock metric.

        Order matters: ``시가총액`` must not be interpreted as ``시가``.
        """
        normalized = query.lower()
        if "거래량" in query or "체결량" in query or "volume" in normalized:
            return "volume"
        if any(keyword in query for keyword in ("등락률", "수익률", "상승률", "변동률")):
            return "change_rate"
        if "고가" in query:
            return "high_price"
        if "저가" in query:
            return "low_price"
        if "시가총액" not in query and re.search(r"(?<!총)시가", query):
            return "open_price"
        return "close_price"

    def parse_stock_name(self, query: str) -> Optional[str]:
        """Extract stock name from query

        Priority:
        1. Longer alias matches first (e.g., 'LX하우시스우' before 'LX하우시스')
        2. Preferred stock suffixes (우, 1우, 2우B) get exact match priority
        3. "A 우선주" pattern -> try "A우" first

        Examples:
            'LX하우시스우의 종가' -> 'LX하우시스우' (not 'LX하우시스')
            '삼성전자1우 시가' -> '삼성전자1우' (not '삼성전자')
            'SK텔레콤 우선주 종가' -> 'SK텔레콤우' if exists, else 'SK텔레콤'
        """
        # Alias data is immutable, so sort it once process-wide.
        sorted_aliases = get_sorted_alias_items()

        # Step 1: "A 우선주" 패턴 처리 - "A우"로 먼저 검색 시도
        preferred_match = re.search(r'([가-힣A-Za-z0-9]+)\s*우선주', query)
        if preferred_match:
            base_name = preferred_match.group(1).strip()
            # "A우" 형태로 우선주 검색
            preferred_candidates = [
                f"{base_name}우",
                f"{base_name}1우",
                f"{base_name}2우",
                f"{base_name}1우B",
                f"{base_name}2우B",
            ]
            for candidate in preferred_candidates:
                official = self.company_extractor.alias_to_official.get(candidate)
                if official:
                    return official

        # Step 2: 기본 매칭 (longest first)
        for alias, official_name in sorted_aliases:
            if alias_occurs_in_text(alias, query):
                return official_name
        return None

    def parse_percentage(self, query: str) -> List[Tuple[str, float]]:
        """Extract percentage values with operators from query

        Examples:
            "+5% 이상" -> [(">=", 5.0)]
            "-5% 이하" -> [("<=", -5.0)]
            "5% 이상" -> [(">=", 5.0)]
            "+7% 이상이면서 300% 이상 증가" -> [(">=", 7.0), (">=", 300.0)]
        """
        results = []
        matched_positions = set()  # Track matched positions to avoid duplicates

        # Pattern 1: Signed percentages (most specific - match first)
        # -5% 이하, +5% 이상
        signed_patterns = [
            (r'([+-])\s*(\d+(?:\.\d+)?)\s*%\s*이상', ">="),
            (r'([+-])\s*(\d+(?:\.\d+)?)\s*%\s*이하', "<="),
        ]

        for pattern, operator in signed_patterns:
            for match in re.finditer(pattern, query):
                pos = match.start()
                if pos in matched_positions:
                    continue

                sign = match.group(1)
                value = float(match.group(2))
                if sign == "-":
                    value = -value
                results.append((operator, value))
                matched_positions.add(pos)

        # Pattern 2: Unsigned percentages (only if not already matched)
        # 5% 이상, 5% 이하, 300% 증가
        unsigned_patterns = [
            (r'(\d+(?:\.\d+)?)\s*%\s*이상', ">="),
            (r'(\d+(?:\.\d+)?)\s*%\s*초과', ">"),
            (r'(\d+(?:\.\d+)?)\s*%\s*이하', "<="),
            (r'(\d+(?:\.\d+)?)\s*%\s*미만', "<"),
            (r'(\d+(?:\.\d+)?)\s*%\s*(?:이상\s*)?증가', ">="),  # 300% 증가
        ]

        for pattern, operator in unsigned_patterns:
            for match in re.finditer(pattern, query):
                # Check if this position overlaps with already matched signed pattern
                pos = match.start()
                # Skip if within 3 chars of an already matched position (handles +/- prefix)
                if any(abs(pos - mp) <= 3 for mp in matched_positions):
                    continue

                value = float(match.group(1))
                results.append((operator, value))
                matched_positions.add(pos)

        return results

    def parse_price(self, query: str) -> Dict[str, Optional[float]]:
        """Extract price range from query

        Supports various Korean price expressions:
        - "1만원 이상", "5만원 이하"
        - "1만원에서 5만원 사이"
        - "1만원부터 5만원까지"
        - "1만원~5만원", "10000원~50000원"
        - "1만원 이상 5만원 이하"
        """
        result = {"min": None, "max": None}

        # Dates and technical thresholds must never be interpreted as prices.
        price_query = query
        date_patterns = [
            r'\b\d{4}[-./]\d{1,2}[-./]\d{1,2}\b',
            r'\b\d{4}년\s*\d{1,2}월\s*\d{1,2}일\b',
            r'\b\d{1,2}월\s*\d{1,2}일\b',
            r'(?<!\d)(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])(?!\d)',
        ]
        for date_pattern in date_patterns:
            price_query = re.sub(date_pattern, ' ', price_query)

        query_without_market_cap = price_query.replace("시가총액", "")
        has_price_keyword = bool(
            re.search(r'(종가|가격|주가|고가|저가|마감가|현재가)', query_without_market_cap)
        )

        def is_price_expression(match_text: str, whole_pattern: str) -> bool:
            has_price_unit = bool(re.search(r'(원|만|천|백)', match_text))
            standalone = re.fullmatch(whole_pattern, price_query.strip()) is not None
            return has_price_unit or has_price_keyword or standalone

        # Parse Korean number expressions (e.g., 1만5천원, 10만원)
        def parse_korean_price(text: str) -> Optional[float]:
            """Parse Korean price expressions like 1만원, 1만5천원, 10000원"""
            if not text:
                return None

            total = 0

            # Try to match 만 (10000)
            man_match = re.search(r'(\d+)\s*만', text)
            if man_match:
                total += int(man_match.group(1)) * 10000

            # Try to match 천 (1000)
            cheon_match = re.search(r'(\d+)\s*천', text)
            if cheon_match:
                total += int(cheon_match.group(1)) * 1000

            # Try to match 백 (100)
            baek_match = re.search(r'(\d+)\s*백', text)
            if baek_match:
                total += int(baek_match.group(1)) * 100

            # Simple number with 원 (only if no 만/천/백 found)
            if total == 0:
                simple_match = re.search(r'(\d+)\s*원?', text)
                if simple_match:
                    total = int(simple_match.group(1))

            return float(total) if total > 0 else None

        # Pattern 1: Range expressions "X에서 Y 사이", "X부터 Y까지"
        range_patterns = [
            # "1만원에서 5만원 사이"
            r'(\d+만?\d*천?\d*원?)\s*에서\s*(\d+만?\d*천?\d*원?)\s*사이',
            # "1만원부터 5만원까지"
            r'(\d+만?\d*천?\d*원?)\s*부터\s*(\d+만?\d*천?\d*원?)\s*까지',
            # "1만원~5만원", "10000~50000"
            r'(\d+만?\d*천?\d*원?)\s*[~\-]\s*(\d+만?\d*천?\d*원?)',
        ]

        for pattern in range_patterns:
            match = re.search(pattern, price_query)
            if match and is_price_expression(
                match.group(0),
                r'\d+만?\d*천?\d*원?\s*(?:에서|부터|[~-])\s*'
                r'\d+만?\d*천?\d*원?\s*(?:사이|까지)?'
            ):
                min_price = parse_korean_price(match.group(1))
                max_price = parse_korean_price(match.group(2))
                if min_price and max_price:
                    result["min"] = min_price
                    result["max"] = max_price
                    return result

        # Pattern 2: Individual bounds "X원 이상", "Y원 이하"
        bound_patterns = [
            (r'(\d+만?\d*천?\d*원?)\s*이상', "min"),
            (r'(\d+만?\d*천?\d*원?)\s*이하', "max"),
        ]

        for pattern, key in bound_patterns:
            match = re.search(pattern, price_query)
            if match and is_price_expression(
                match.group(0),
                r'\d+만?\d*천?\d*원?\s*(?:이상|이하)'
            ):
                price = parse_korean_price(match.group(1))
                if price:
                    result[key] = price

        return result

    def parse_volume(self, query: str) -> Optional[int]:
        """Extract volume threshold from query"""
        # N만주, N천주 patterns
        volume_match = re.search(r'(\d+)\s*(만|천)?\s*주', query)
        if volume_match:
            value = int(volume_match.group(1))
            unit = volume_match.group(2)
            if unit == "만":
                value *= 10000
            elif unit == "천":
                value *= 1000
            return value

        return None

    def parse_volume_condition(self, query: str) -> Optional[Dict[str, Any]]:
        """Extract an absolute volume threshold and preserve its operator."""
        match = re.search(
            r'(?:거래량|체결량)\s*(\d[\d,]*)\s*(만|천)?\s*주?\s*'
            r'(이상|초과|이하|미만)',
            query,
        )
        if not match:
            return None
        value = int(match.group(1).replace(',', ''))
        unit = match.group(2)
        if unit == '만':
            value *= 10_000
        elif unit == '천':
            value *= 1_000
        operator = {'이상': '>=', '초과': '>', '이하': '<=', '미만': '<'}[match.group(3)]
        return {'value': value, 'operator': operator, 'expression': match.group(0)}

    def parse_volume_ma_condition(self, query: str) -> Optional[Dict[str, Any]]:
        """Extract volume vs moving average condition

        Supports expressions like:
        - "20일 평균 대비 20% 이상"
        - "20일선 대비 30% 급증"
        - "MA20 대비 50%"

        Examples:
            "20일 평균 대비 20% 이상 급증" -> {'ma_days': 20, 'threshold_pct': 20.0, 'operator': '>='}
            "5일선 대비 10% 넘게" -> {'ma_days': 5, 'threshold_pct': 10.0, 'operator': '>='}

        Returns:
            Dict with ma_days, threshold_pct, operator or None if not matched
        """
        patterns = [
            # "20일 평균 대비 20% 이상/급증/넘게"
            r'(\d+)일\s*(?:평균|선)\s*대비\s*(\d+(?:\.\d+)?)\s*%\s*(?:이상|넘게|급증|폭증)?',
            # "MA20 대비 20%"
            r'[Mm][Aa](\d+)\s*대비\s*(\d+(?:\.\d+)?)\s*%',
        ]

        for pattern in patterns:
            match = re.search(pattern, query)
            if match:
                ma_days = int(match.group(1))
                threshold_pct = float(match.group(2))
                return {
                    'ma_days': ma_days,
                    'threshold_pct': threshold_pct,
                    'operator': '>=',
                }

        return None

    def parse_market(self, query: str) -> Optional[str]:
        """Extract market type from query"""
        return detect_market(query)

    def parse_market_cap_grade(self, query: str) -> Optional[str]:
        """Extract KRX market-cap grade labels used by Task 9."""
        for grade in ("대형주", "중형주", "소형주"):
            if grade in query:
                return grade
        return None

    def parse_explicit_limit(self, query: str) -> Optional[int]:
        """Return an explicitly requested result count, otherwise ``None``."""
        patterns = (
            r'(?:상위|최대|top\s*)\s*(\d{1,3})\s*(?:개|종목)?',
            r'(\d{1,3})\s*개\s*(?:종목|주식)',
            r'(?:종목|주식)\s*(\d{1,3})\s*개(?:만)?',
        )
        for pattern in patterns:
            match = re.search(pattern, query, re.IGNORECASE)
            if match:
                return max(1, min(int(match.group(1)), 100))
        return None

    def parse_limit(self, query: str, default: int = 5) -> int:
        """Extract a bounded top-N/list limit."""
        return self.parse_explicit_limit(query) or default

    def parse_rsi_condition(self, query: str) -> Optional[Dict[str, Any]]:
        """Extract an explicit RSI threshold condition.

        Examples:
            ``RSI 70 이상`` -> ``>= 70`` / overbought
            ``RSI가 30 이하`` -> ``<= 30`` / oversold
        """
        match = re.search(
            r'(?i)(?<![A-Za-z0-9])RSI(?![A-Za-z0-9])'
            r'\s*(?:값|지표)?\s*(?:가|는|이)?\s*'
            r'(\d{1,3}(?:\.\d+)?)\s*'
            r'(이상|초과|이하|미만)',
            query,
        )
        if not match:
            return None

        threshold = float(match.group(1))
        if not 0 <= threshold <= 100:
            return None

        korean_operator = match.group(2)
        operator_map = {"이상": ">=", "초과": ">", "이하": "<=", "미만": "<"}
        operator = operator_map[korean_operator]
        signal_type = "RSI_OVERBOUGHT" if operator in (">=", ">") else "RSI_OVERSOLD"
        return {
            "threshold": threshold,
            "operator": operator,
            "signal_type": signal_type,
            "expression": f"RSI {threshold:g} {korean_operator}",
        }

    def parse_signal_type(self, query: str) -> Optional[str]:
        """Extract technical signal type from query."""
        explicit_rsi = self.parse_rsi_condition(query)
        if explicit_rsi:
            return explicit_rsi["signal_type"]
        return detect_signal_type(query)

    def _extract_company_mentions(self, query: str) -> List[Tuple[int, int, str]]:
        """Return non-overlapping company mentions in textual order."""
        candidates: List[Tuple[int, int, str, int]] = []
        for alias, official in get_sorted_alias_items():
            for start, end in find_alias_occurrences(alias, query):
                candidates.append((start, end, official, len(alias)))
        candidates.sort(key=lambda item: (item[0], -item[3], item[1]))
        selected: List[Tuple[int, int, str]] = []
        for start, end, official, _ in candidates:
            if any(not (end <= s or start >= e) for s, e, _ in selected):
                continue
            selected.append((start, end, official))
        return sorted(selected, key=lambda item: item[0])

    @staticmethod
    def _clean_comparison_candidate(text: str) -> str:
        cleaned = re.sub(
            r'\b\d{2,4}[./-]\d{1,2}[./-]\d{1,2}\b|'
            r'\b\d{1,2}월\s*\d{1,2}일\b',
            ' ',
            text,
        )
        cleaned = re.sub(
            r'(거래량|체결량|시가총액|시총|종가|마감가|등락률|수익률|변동률|'
            r'비교|중|기준|누가|어느|더|큰|높은|많은|낮은|작은|종목|주식|은|는|이|가|을|를|해줘|알려줘)',
            ' ',
            cleaned,
        )
        return re.sub(r'\s+', ' ', cleaned).strip(' ,，?')

    def parse_comparison(self, query: str) -> Dict[str, Any]:
        """Extract two comparison targets independently of date/metric order."""
        result = {"is_comparison": False, "stock_names": [], "metric": None}
        if not detect_comparison(query):
            return result
        result["is_comparison"] = True

        mentions = self._extract_company_mentions(query)
        stock_names = [official for _, _, official in mentions]

        if len(stock_names) < 2:
            connectors = re.split(r'\s*(?:와|과|이랑|랑|하고|vs|VS|Vs|,|，)\s*', query, maxsplit=1)
            if len(connectors) == 2:
                raw_candidates = [self._clean_comparison_candidate(part) for part in connectors]
                resolved: List[str] = []
                for raw in raw_candidates:
                    if not raw:
                        continue
                    official = self.company_extractor.alias_to_official.get(raw)
                    if official:
                        resolved.append(official)
                        continue
                    nested = self._extract_company_mentions(raw)
                    resolved.append(nested[0][2] if nested else raw)
                if len(resolved) >= 2:
                    stock_names = resolved[:2]

        result["stock_names"] = stock_names[:2]
        result["metric"] = detect_compare_metric(query) or self.parse_price_metric(query)
        return result

    def parse_date_range(self, query: str) -> Optional[Dict[str, str]]:
        """Extract and validate a date range."""
        result = parse_date_range_expression(query, today=get_application_today())
        if result.value:
            return {"start_date": result.start_date, "end_date": result.end_date}
        return None

    def parse_cross_count_query(self, query: str) -> Dict[str, Any]:
        """
        Parse cross count query for period-based technical analysis.

        Examples:
            "삼성전자는 2024-06-01부터 2025-06-30까지 데드크로스 또는 골든크로스가 몇 번 발생했어?"
            -> {
                "is_cross_count": True,
                "stock_name": "삼성전자",
                "date_range": {"start_date": "2024-06-01", "end_date": "2025-06-30"},
                "signal_type": "CROSS_INTEGRATED",  # or "GOLDEN_CROSS" / "DEAD_CROSS"
            }
        """
        result = {
            "is_cross_count": False,
            "stock_name": None,
            "date_range": None,
            "signal_type": None,
        }

        if not detect_cross_count_query(query):
            return result

        result["is_cross_count"] = True
        result["stock_name"] = self.parse_stock_name(query)
        result["date_range"] = self.parse_date_range(query)

        # Determine signal type (normalize spacing first)
        normalized_query = _normalize_cross_keywords(query)
        if detect_integrated_cross(query):
            result["signal_type"] = "CROSS_INTEGRATED"
        elif "골든크로스" in normalized_query:
            result["signal_type"] = "GOLDEN_CROSS"
        elif "데드크로스" in normalized_query:
            result["signal_type"] = "DEAD_CROSS"
        else:
            result["signal_type"] = "CROSS_INTEGRATED"  # Default to both

        return result

    def parse_market_index_query(self, query: str) -> Dict[str, Any]:
        """
        Parse market index query.

        Examples:
            "2024-12-20 KOSPI 지수는?" -> {
                "is_index_query": True,
                "index_code": "KOSPI",
                "trade_date": "2024-12-20"
            }
            "코스피 지수 알려줘" -> {
                "is_index_query": True,
                "index_code": "KOSPI",
                "trade_date": None  # Use today or latest
            }
        """
        result = {
            "is_index_query": False,
            "index_code": None,
            "trade_date": None,
        }

        if not detect_market_index_query(query):
            return result

        result["is_index_query"] = True
        info = extract_index_query_info(query)
        if info:
            result["index_code"] = info.get("index_code")
            result["trade_date"] = info.get("trade_date")

        # If no date specified, use parse_date for relative dates
        if not result["trade_date"]:
            result["trade_date"] = self.parse_date(query)

        return result

    def parse_stock_code(self, query: str) -> Optional[str]:
        """
        Extract stock code from query.

        Examples:
            "017670 종목" -> "017670"
            "005930의 종가" -> "005930"
        """
        # 6-digit stock code pattern
        code_match = re.search(r'\b(\d{6})\b', query)
        if code_match:
            return code_match.group(1)
        return None

    def parse_stock_codes(self, query: str) -> Optional[List[str]]:
        """
        Extract multiple stock codes from query for comparison queries.

        Returns list of stock codes if comparison detected, None otherwise.
        """
        comparison = self.parse_comparison(query)
        if not comparison.get("is_comparison") or not comparison.get("stock_names"):
            return None

        # Resolve stock names to codes
        stock_codes = []
        for stock_name in comparison["stock_names"]:
            # Get stock code from company extractor
            code = self._get_stock_code_by_name(stock_name)
            if code:
                stock_codes.append(code)

        return stock_codes if len(stock_codes) >= 2 else None

    def _get_stock_code_by_name(self, stock_name: str) -> Optional[str]:
        """
        Resolve stock name to stock code via company extractor.
        """
        try:
            # company_extractor has official_to_code or similar mapping
            if hasattr(self.company_extractor, 'official_to_code'):
                return self.company_extractor.official_to_code.get(stock_name)
            # Fallback: try to find in data
            if hasattr(self.company_extractor, 'companies_df'):
                df = self.company_extractor.companies_df
                match = df[df['stock_name'] == stock_name]
                if not match.empty:
                    code = match.iloc[0].get('stock_code')
                    if code:
                        return str(code).zfill(6)
        except Exception:
            pass
        return None

    def parse_canonical_params(self, query: str) -> Dict[str, Any]:
        """
        Parse canonical parameters from original_query.

        [1선 방어: Parameter Injection]
        이 함수가 반환하는 값만 DB 조회 파라미터로 사용해야 함.
        LLM이 생성한 값은 절대 사용 금지.

        Returns:
            {
                'trade_date': 'YYYY-MM-DD' or None,       # 단일 날짜
                'start_date': 'YYYY-MM-DD' or None,       # 기간 시작일
                'end_date': 'YYYY-MM-DD' or None,         # 기간 종료일
                'stock_code': '017670' or None,           # 단일 종목코드
                'stock_codes': ['..', '..'] or None,      # 비교용 종목코드 리스트
                'stock_name': 'SK텔레콤' or None,         # 종목명 (공식명)
                'stock_names': ['..', '..'] or None,      # 비교용 종목명 리스트
                'market': 'KOSPI' | 'KOSDAQ' or None,     # 시장 구분
                'index_code': 'KOSPI' | 'KOSDAQ' or None, # 지수 코드
            }
        """
        result = {
            'trade_date': None,
            'start_date': None,
            'end_date': None,
            'stock_code': None,
            'stock_codes': None,
            'stock_name': None,
            'stock_names': None,
            'market': None,
            'index_code': None,
            'volume_ma_condition': None,
            'metric': None,
            'date_error': None,
        }

        # 1. 날짜 파싱 (단일 또는 범위)
        result['date_error'] = self.parse_date_error(query)
        date_range = self.parse_date_range(query)
        if date_range:
            result['start_date'] = date_range.get('start_date')
            result['end_date'] = date_range.get('end_date')
        else:
            result['trade_date'] = self.parse_date(query)

        # 2. 종목 파싱
        # 비교 쿼리 확인
        comparison = self.parse_comparison(query)
        if comparison.get("is_comparison") and comparison.get("stock_names"):
            result['stock_names'] = comparison["stock_names"]
            result['stock_codes'] = self.parse_stock_codes(query)
        else:
            # 단일 종목
            result['stock_name'] = self.parse_stock_name(query)
            # 직접 종목코드가 있으면 사용
            direct_code = self.parse_stock_code(query)
            if direct_code:
                result['stock_code'] = direct_code
            elif result['stock_name']:
                # 종목명으로 코드 조회
                result['stock_code'] = self._get_stock_code_by_name(result['stock_name'])

        # 3. 시장 구분
        result['market'] = self.parse_market(query)

        # 4. 지수 쿼리 확인
        market_index = self.parse_market_index_query(query)
        if market_index.get("is_index_query"):
            result['index_code'] = market_index.get("index_code")
            # 지수 쿼리의 날짜가 있으면 trade_date로
            if market_index.get("trade_date"):
                result['trade_date'] = market_index.get("trade_date")

        # 5. 거래량 MA 조건 (예: "20일 평균 대비 20% 이상")
        result['volume_ma_condition'] = self.parse_volume_ma_condition(query)
        result['metric'] = self.parse_price_metric(query)

        return result

    def parse_query(self, query: str) -> Dict[str, Any]:
        """Parse query into a structured, calendar-validated representation."""
        comparison = self.parse_comparison(query)
        cross_count = self.parse_cross_count_query(query)
        market_index = self.parse_market_index_query(query)
        rsi_condition = self.parse_rsi_condition(query)
        today = get_application_today()
        date_range_result = parse_date_range_expression(query, today=today)
        date_result = parse_date_expression(query, today=today)
        date_error = date_range_result.error or date_result.error
        date_range = None
        if date_range_result.value:
            date_range = {
                "start_date": date_range_result.start_date,
                "end_date": date_range_result.end_date,
            }

        return {
            "date": date_result.value,
            "date_error": date_error,
            "date_range": date_range,
            "stock_name": self.parse_stock_name(query),
            "price_metric": self.parse_price_metric(query),
            "percentages": self.parse_percentage(query),
            "price_range": self.parse_price(query),
            "volume": self.parse_volume(query),
            "volume_condition": self.parse_volume_condition(query),
            "volume_ma_condition": self.parse_volume_ma_condition(query),
            "market": self.parse_market(query),
            "market_cap_grade": self.parse_market_cap_grade(query),
            "limit": self.parse_limit(query),
            "explicit_limit": self.parse_explicit_limit(query),
            "signal_type": rsi_condition["signal_type"] if rsi_condition else self.parse_signal_type(query),
            "rsi_condition": rsi_condition,
            "comparison": comparison,
            "cross_count": cross_count,
            "market_index": market_index,
            "original_query": query,
            "canonical_params": self.parse_canonical_params(query),
        }

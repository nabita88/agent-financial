"""
Stock data repository - Thin DB Access Layer

Rules:
- No business logic
- No derived fields (calculations done in service layer)
- No fallback to CSV/JSON
- stock_peer_groups is the Single Source of Truth
"""
from datetime import date, datetime
from typing import List, Optional, Dict, Any, Sequence
from sqlalchemy import text
from sqlalchemy.orm import Session


def _date_to_iso(value: Any) -> Optional[str]:
    """Normalize DB date values from SQLite/MariaDB to ``YYYY-MM-DD``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text_value = str(value).strip()
    return text_value[:10] if text_value else None


# =============================================================================
# 1. StockPeerGroupsRepository (Single Source of Truth)
# =============================================================================
class StockPeerGroupsRepository:
    """Repository for stock_peer_groups table (Master Data)"""

    TABLE = "stock_peer_groups"

    def __init__(self, session: Session):
        self.session = session

    def get_by_stock_name(self, stock_name: str) -> Optional[Dict[str, Any]]:
        """Get stock master by stock_name"""
        query = text(f"""
            SELECT id, stock_code, stock_name, create_date, end_date,
                   market, sector, industry_code, close_price,
                   market_cap, market_cap_grade, peer_group, corp_code,
                   created_at, updated_at
            FROM {self.TABLE}
            WHERE stock_name = :stock_name
        """)
        result = self.session.execute(query, {"stock_name": stock_name}).fetchone()
        return dict(result._mapping) if result else None

    def list_by_market_cap_grade(
        self,
        grade: str,
        market: Optional[str] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """List stocks by the KRX market-cap grade used in the benchmark."""
        grade_aliases = {
            "대형주": ("대형주", "LARGE", "A"),
            "중형주": ("중형주", "MID", "B"),
            "소형주": ("소형주", "SMALL", "C"),
        }
        allowed = grade_aliases.get(grade)
        if not allowed:
            return []
        limit = max(1, min(int(limit), 100))
        conditions = ["market_cap_grade IN (:grade_ko, :grade_en, :grade_code)"]
        params: Dict[str, Any] = {
            "grade_ko": allowed[0],
            "grade_en": allowed[1],
            "grade_code": allowed[2],
            "limit": limit,
        }
        if market:
            conditions.append("market = :market")
            params["market"] = market
        query = text(f"""
            SELECT stock_code, stock_name, market, sector, market_cap, market_cap_grade
            FROM {self.TABLE}
            WHERE {' AND '.join(conditions)}
            ORDER BY market_cap DESC, stock_code ASC
            LIMIT :limit
        """)
        rows = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in rows]

class MarketIndicesRepository:
    """Repository for market_indices table"""

    TABLE = "market_indices"

    def __init__(self, session: Session):
        self.session = session

    def get_by_index_and_date(
        self, index_code: str, trade_date: str
    ) -> Optional[Dict[str, Any]]:
        """Get index data for a specific index and date"""
        query = text(f"""
            SELECT index_code, trade_date, close_value, change_rate
            FROM {self.TABLE}
            WHERE index_code = :index_code AND trade_date = :trade_date
        """)
        result = self.session.execute(
            query, {"index_code": index_code, "trade_date": trade_date}
        ).fetchone()
        return dict(result._mapping) if result else None

    def list_by_date(self, trade_date: str) -> List[Dict[str, Any]]:
        """List all indices for a specific date"""
        query = text(f"""
            SELECT index_code, trade_date, close_value, change_rate
            FROM {self.TABLE}
            WHERE trade_date = :trade_date
        """)
        results = self.session.execute(query, {"trade_date": trade_date}).fetchall()
        return [dict(row._mapping) for row in results]

    def get_latest_trade_date(self, index_code: Optional[str] = None) -> Optional[str]:
        """Return the most recent available index date.

        ``index_code`` narrows the lookup to KOSPI/KOSDAQ.  The method keeps
        the repository thin: it only reads ``MAX(trade_date)`` and normalizes
        the database-specific date representation.
        """
        conditions = []
        params: Dict[str, Any] = {}
        if index_code:
            conditions.append("index_code = :index_code")
            params["index_code"] = index_code

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        query = text(f"""
            SELECT MAX(trade_date) AS latest_trade_date
            FROM {self.TABLE}
            {where_clause}
        """)
        value = self.session.execute(query, params).scalar()
        return _date_to_iso(value)


# =============================================================================
# 5. StockDailyViewRepository (v_stock_daily)
# =============================================================================
class StockDailyViewRepository:
    """Repository for v_stock_daily view (joined data)"""

    VIEW = "v_stock_daily"

    def __init__(self, session: Session):
        self.session = session

    def get_by_stock_and_date(
        self, stock_code: str, trade_date: str
    ) -> Optional[Dict[str, Any]]:
        """Get full stock data (price + master + indicators)"""
        query = text(f"""
            SELECT stock_code, stock_name, trade_date,
                   open_price, high_price, low_price, close_price, volume,
                   market, sector, industry_code, market_cap, market_cap_grade, peer_group,
                   volume_change_pct, rsi, ma5, ma20, ma60,
                   bollinger_upper, bollinger_middle, bollinger_lower, volume_ma20
            FROM {self.VIEW}
            WHERE stock_code = :stock_code AND trade_date = :trade_date
        """)
        result = self.session.execute(
            query, {"stock_code": stock_code, "trade_date": trade_date}
        ).fetchone()
        return dict(result._mapping) if result else None

    def list_by_date(
        self,
        trade_date: str,
        market: Optional[str] = None,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """List stocks with full data for a date"""
        conditions = ["trade_date = :trade_date"]
        params: Dict[str, Any] = {"trade_date": trade_date}

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        limit_clause = ""
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise TypeError("limit must be an integer or None")
            if limit <= 0:
                raise ValueError("limit must be greater than zero")
            limit_clause = "LIMIT :limit"
            params["limit"] = limit

        query = text(f"""
            SELECT stock_code, stock_name, trade_date,
                   open_price, high_price, low_price, close_price, volume,
                   market, sector, rsi, ma5, ma20
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY volume DESC
            {limit_clause}
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_latest_trade_date(
        self,
        stock_name: Optional[str] = None,
        market: Optional[str] = None,
    ) -> Optional[str]:
        """Return the latest available stock-data date for an optional scope."""
        conditions: List[str] = []
        params: Dict[str, Any] = {}

        if stock_name:
            conditions.append("stock_name = :stock_name")
            params["stock_name"] = stock_name
        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        query = text(f"""
            SELECT MAX(trade_date) AS latest_trade_date
            FROM {self.VIEW}
            {where_clause}
        """)
        value = self.session.execute(query, params).scalar()
        return _date_to_iso(value)

    def has_data_for_date(
        self,
        target_date: str,
        stock_name: Optional[str] = None,
        market: Optional[str] = None,
    ) -> bool:
        """Return whether at least one row exists for the requested date/scope."""
        conditions = ["trade_date = :target_date"]
        params: Dict[str, Any] = {"target_date": target_date}

        if stock_name:
            conditions.append("stock_name = :stock_name")
            params["stock_name"] = stock_name
        if market:
            conditions.append("market = :market")
            params["market"] = market

        query = text(f"""
            SELECT 1
            FROM {self.VIEW}
            WHERE {' AND '.join(conditions)}
            LIMIT 1
        """)
        return self.session.execute(query, params).first() is not None

    def get_latest_common_trade_date(self, stock_names: Sequence[str]) -> Optional[str]:
        """Return the latest date where every requested stock has a row."""
        unique_names = list(dict.fromkeys(name for name in stock_names if name))
        if not unique_names:
            return None

        placeholders = []
        params: Dict[str, Any] = {"required_count": len(unique_names)}
        for index, name in enumerate(unique_names):
            key = f"stock_name_{index}"
            placeholders.append(f":{key}")
            params[key] = name

        query = text(f"""
            SELECT MAX(common_date) AS latest_trade_date
            FROM (
                SELECT trade_date AS common_date
                FROM {self.VIEW}
                WHERE stock_name IN ({', '.join(placeholders)})
                GROUP BY trade_date
                HAVING COUNT(DISTINCT stock_name) = :required_count
            ) AS common_dates
        """)
        value = self.session.execute(query, params).scalar()
        return _date_to_iso(value)

    def get_stock_by_date(
        self,
        stock_name: str,
        target_date: str
    ) -> Optional[Dict[str, Any]]:
        """
        종목명 + 날짜로 주가 데이터 조회 (Task 1용)

        Note: stock_code가 아닌 stock_name으로 조회
        """
        query = text(f"""
            SELECT stock_code, stock_name, trade_date,
                   open_price, high_price, low_price, close_price, volume,
                   change_rate, market, sector
            FROM {self.VIEW}
            WHERE stock_name = :stock_name AND trade_date = :target_date
        """)
        result = self.session.execute(
            query, {"stock_name": stock_name, "target_date": target_date}
        ).fetchone()
        return dict(result._mapping) if result else None

    def get_stocks_by_price_change(
        self,
        target_date: str,
        change_rate: float,
        operator: str = ">=",
        market: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        등락률 조건으로 종목 필터링 (Task 2용)

        Args:
            target_date: 조회 날짜
            change_rate: 등락률 기준값 (%)
            operator: 비교 연산자 (>=, <=, >, <)
            market: KOSPI/KOSDAQ 필터
        """
        # 연산자 검증 (SQL Injection 방지)
        valid_ops = {">=", "<=", ">", "<", "="}
        if operator not in valid_ops:
            operator = ">="

        conditions = [
            "trade_date = :target_date",
            "change_rate IS NOT NULL",
            f"change_rate {operator} :change_rate"
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "change_rate": change_rate
        }

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume,
                   change_rate, market
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY change_rate DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_stocks_by_volume(
        self,
        target_date: str,
        volume: Optional[int] = None,
        operator: str = ">=",
        market: Optional[str] = None,
        min_volume: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Filter stocks by an absolute volume threshold.

        ``min_volume`` remains as a backward-compatible keyword for older
        callers, while new code preserves 이상/이하/초과/미만 via ``operator``.
        """
        threshold = volume if volume is not None else min_volume
        if threshold is None:
            return []
        valid_ops = {">=", "<=", ">", "<", "="}
        operator = operator if operator in valid_ops else ">="
        conditions = [
            "trade_date = :target_date",
            f"volume {operator} :volume",
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "volume": int(threshold),
        }
        if market:
            conditions.append("market = :market")
            params["market"] = market
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume, market
            FROM {self.VIEW}
            WHERE {' AND '.join(conditions)}
            ORDER BY volume {'ASC' if operator in ('<=', '<') else 'DESC'}
        """)
        rows = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in rows]

    def get_stocks_by_volume_change(
        self,
        target_date: str,
        change_rate: float,
        market: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        거래량 변화율 조건으로 종목 필터링 (Task 2용)

        Note: volume_change_pct 컬럼은 stock_indicators_daily에서 JOIN됨
        """
        conditions = [
            "trade_date = :target_date",
            "volume_change_pct IS NOT NULL",
            "volume_change_pct >= :change_rate"
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "change_rate": change_rate
        }

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume,
                   volume_change_pct, market
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY volume_change_pct DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_stocks_by_volume_vs_ma(
        self,
        target_date: str,
        ma_days: int = 20,
        threshold_pct: float = 20.0,
        market: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        거래량이 N일 이동평균 대비 X% 이상인 종목 필터링 (Task 2용)

        조건: volume >= volume_ma{N} * (1 + threshold_pct/100)

        예시:
            "20일 평균 대비 20% 이상 급증" -> ma_days=20, threshold_pct=20
            => volume >= volume_ma20 * 1.2

        Args:
            target_date: 조회 날짜 (YYYY-MM-DD)
            ma_days: 이동평균 일수 (5, 20, 60 지원, 기본 20)
            threshold_pct: 초과 비율 (%, 기본 20)
            market: 시장 필터 (KOSPI, KOSDAQ)
            limit: 최대 결과 수

        Returns:
            종목 리스트 (volume 기준 내림차순)
        """
        # volume_ma20만 지원 (다른 MA는 컬럼이 없음)
        if ma_days != 20:
            # 20일 외에는 volume_ma 컬럼이 없으므로, 20일로 폴백
            ma_days = 20

        ma_column = "volume_ma20"

        # 비율 계산: threshold_pct=20 -> multiplier=1.2
        multiplier = 1 + (threshold_pct / 100)

        conditions = [
            "trade_date = :target_date",
            f"{ma_column} IS NOT NULL",
            f"{ma_column} > 0",
            f"volume >= {ma_column} * :multiplier"
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "multiplier": multiplier
        }

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume,
                   {ma_column} as volume_ma,
                   ROUND((volume / {ma_column} - 1) * 100, 2) as volume_vs_ma_pct,
                   market
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY volume DESC
            LIMIT :limit
        """)
        params["limit"] = limit
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_stocks_by_close_price_range(
        self,
        target_date: str,
        min_price: int = 0,
        max_price: Optional[int] = None,
        market: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        종가 범위로 종목 필터링 (Task 2용)
        """
        conditions = [
            "trade_date = :target_date",
            "close_price >= :min_price"
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "min_price": min_price
        }

        if max_price is not None:
            conditions.append("close_price <= :max_price")
            params["max_price"] = max_price

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume, market
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY close_price DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_complex_condition_stocks(
        self,
        target_date: str,
        price_change_rate: Optional[float] = None,
        volume_change_rate: Optional[float] = None,
        market: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        복합 조건 (등락률 + 거래량 변화율) 필터링 (Task 2용)
        """
        conditions = ["trade_date = :target_date"]
        params: Dict[str, Any] = {"target_date": target_date}

        if price_change_rate is not None:
            conditions.append("change_rate IS NOT NULL")
            conditions.append("change_rate >= :price_change_rate")
            params["price_change_rate"] = price_change_rate

        if volume_change_rate is not None:
            conditions.append("volume_change_pct IS NOT NULL")
            conditions.append("volume_change_pct >= :volume_change_rate")
            params["volume_change_rate"] = volume_change_rate

        if market:
            conditions.append("market = :market")
            params["market"] = market

        where_clause = " AND ".join(conditions)
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, volume,
                   change_rate, volume_change_pct, market
            FROM {self.VIEW}
            WHERE {where_clause}
            ORDER BY change_rate DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_stocks_by_rsi(
        self,
        target_date: str,
        rsi_threshold: float,
        signal_type: str,
        operator: Optional[str] = None,
        market: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Filter stocks by an RSI threshold, optionally within one market."""
        default_operator = ">=" if signal_type == "RSI_OVERBOUGHT" else "<="
        safe_operator = operator or default_operator
        if safe_operator not in {">=", ">", "<=", "<"}:
            raise ValueError(f"Unsupported RSI operator: {safe_operator}")
        if signal_type == "RSI_OVERBOUGHT" and safe_operator not in {">=", ">"}:
            raise ValueError("Overbought RSI conditions require >= or >")
        if signal_type == "RSI_OVERSOLD" and safe_operator not in {"<=", "<"}:
            raise ValueError("Oversold RSI conditions require <= or <")

        conditions = [
            "trade_date = :target_date",
            "rsi IS NOT NULL",
            f"rsi {safe_operator} :rsi_threshold",
        ]
        params: Dict[str, Any] = {
            "target_date": target_date,
            "rsi_threshold": rsi_threshold,
        }
        if market:
            conditions.append("market = :market")
            params["market"] = market
        order = "DESC" if signal_type == "RSI_OVERBOUGHT" else "ASC"
        query = text(f"""
            SELECT stock_code, stock_name, trade_date, close_price, rsi, market
            FROM {self.VIEW}
            WHERE {' AND '.join(conditions)}
            ORDER BY rsi {order}
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_golden_cross_stocks(
        self,
        target_date: str,
        market: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return stocks that crossed above MA20 on the target date."""
        market_condition = " AND t.market = :market" if market else ""
        params: Dict[str, Any] = {"target_date": target_date}
        if market:
            params["market"] = market
        query = text(f"""
            SELECT t.stock_code, t.stock_name, t.trade_date,
                   t.close_price, t.ma5, t.ma20, t.market
            FROM {self.VIEW} t
            INNER JOIN {self.VIEW} y
              ON t.stock_code = y.stock_code
              AND y.trade_date = (
                    SELECT MAX(p.trade_date)
                    FROM {self.VIEW} p
                    WHERE p.stock_code = t.stock_code
                      AND p.trade_date < t.trade_date
              )
            WHERE t.trade_date = :target_date
              {market_condition}
              AND t.ma5 IS NOT NULL AND t.ma20 IS NOT NULL
              AND y.ma5 IS NOT NULL AND y.ma20 IS NOT NULL
              AND t.ma5 > t.ma20
              AND y.ma5 <= y.ma20
            ORDER BY t.volume DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def get_dead_cross_stocks(
        self,
        target_date: str,
        market: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return stocks that crossed below MA20 on the target date."""
        market_condition = " AND t.market = :market" if market else ""
        params: Dict[str, Any] = {"target_date": target_date}
        if market:
            params["market"] = market
        query = text(f"""
            SELECT t.stock_code, t.stock_name, t.trade_date,
                   t.close_price, t.ma5, t.ma20, t.market
            FROM {self.VIEW} t
            INNER JOIN {self.VIEW} y
              ON t.stock_code = y.stock_code
              AND y.trade_date = (
                    SELECT MAX(p.trade_date)
                    FROM {self.VIEW} p
                    WHERE p.stock_code = t.stock_code
                      AND p.trade_date < t.trade_date
              )
            WHERE t.trade_date = :target_date
              {market_condition}
              AND t.ma5 IS NOT NULL AND t.ma20 IS NOT NULL
              AND y.ma5 IS NOT NULL AND y.ma20 IS NOT NULL
              AND t.ma5 < t.ma20
              AND y.ma5 >= y.ma20
            ORDER BY t.volume DESC
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

    def compare_stocks(
        self,
        stock_name_1: str,
        stock_name_2: str,
        target_date: str,
        metric: str = "close_price"
    ) -> Dict[str, Any]:
        """
        두 종목 비교 (Task 6용)

        Args:
            stock_name_1: 첫 번째 종목명
            stock_name_2: 두 번째 종목명
            target_date: 비교 기준일
            metric: 비교 기준 (close_price, volume, market_cap, change_rate)

        Returns:
            {
                "stock_1": {...},
                "stock_2": {...},
                "winner": "종목명" or "tie",
                "metric": "volume",
                "metric_values": {"stock_1": 123, "stock_2": 456}
            }
        """
        # Map metric to column
        metric_column_map = {
            "close_price": "close_price",
            "volume": "volume",
            "market_cap": "market_cap",
            "change_rate": "change_rate",
            "open_price": "open_price",
            "high_price": "high_price",
            "low_price": "low_price",
        }
        column = metric_column_map.get(metric, "close_price")

        query = text(f"""
            SELECT stock_code, stock_name, trade_date,
                   open_price, high_price, low_price, close_price,
                   volume, market_cap, change_rate, market
            FROM {self.VIEW}
            WHERE stock_name IN (:name1, :name2)
              AND trade_date = :target_date
        """)
        results = self.session.execute(
            query, {"name1": stock_name_1, "name2": stock_name_2, "target_date": target_date}
        ).fetchall()

        if len(results) < 2:
            return {
                "error": "하나 이상의 종목 데이터를 찾을 수 없습니다.",
                "found_count": len(results),
            }

        # Parse results
        stock_data = {}
        for row in results:
            data = dict(row._mapping)
            stock_data[data["stock_name"]] = data

        stock_1 = stock_data.get(stock_name_1)
        stock_2 = stock_data.get(stock_name_2)

        if not stock_1 or not stock_2:
            return {
                "error": f"종목 데이터가 불완전합니다: {stock_name_1}, {stock_name_2}",
                "found_stocks": list(stock_data.keys()),
            }

        # Compare values
        val_1 = stock_1.get(column) or 0
        val_2 = stock_2.get(column) or 0

        if val_1 > val_2:
            winner = stock_name_1
        elif val_2 > val_1:
            winner = stock_name_2
        else:
            winner = "tie"

        return {
            "stock_1": stock_1,
            "stock_2": stock_2,
            "winner": winner,
            "metric": metric,
            "metric_values": {
                stock_name_1: val_1,
                stock_name_2: val_2,
            }
        }

    def count_cross_events_in_range(
        self,
        stock_name: str,
        start_date: str,
        end_date: str,
        signal_type: str = "CROSS_INTEGRATED"
    ) -> Dict[str, Any]:
        """
        기간 내 골든크로스/데드크로스 발생 횟수 조회 (Task 3용)

        Args:
            stock_name: 종목명
            start_date: 시작일 (YYYY-MM-DD)
            end_date: 종료일 (YYYY-MM-DD)
            signal_type: GOLDEN_CROSS, DEAD_CROSS, or CROSS_INTEGRATED (both)

        Returns:
            {
                "stock_name": "삼성전자",
                "start_date": "2024-06-01",
                "end_date": "2025-06-30",
                "golden_cross_count": 5,
                "dead_cross_count": 3,
                "total_count": 8,
            }

        Cross Definition:
            - 골든크로스: 당일 ma5 > ma20 AND 전일 ma5 <= ma20
            - 데드크로스: 당일 ma5 < ma20 AND 전일 ma5 >= ma20
            - 경계 포함: start_date와 end_date 모두 포함 (BETWEEN)
            - 동일일 처리: 같은 날 두 신호가 동시에 발생하는 건 불가능 (교차는 상호 배타적)
        """
        params = {
            "stock_name": stock_name,
            "start_date": start_date,
            "end_date": end_date,
        }

        # 골든크로스 count: 당일 ma5 > ma20 AND 전일 ma5 <= ma20
        golden_cross_query = text(f"""
            SELECT COUNT(*) as cnt
            FROM {self.VIEW} t
            INNER JOIN {self.VIEW} y
              ON t.stock_code = y.stock_code
              AND y.trade_date = (
                    SELECT MAX(p.trade_date)
                    FROM {self.VIEW} p
                    WHERE p.stock_code = t.stock_code
                      AND p.trade_date < t.trade_date
              )
            WHERE t.stock_name = :stock_name
              AND t.trade_date BETWEEN :start_date AND :end_date
              AND t.ma5 IS NOT NULL AND t.ma20 IS NOT NULL
              AND y.ma5 IS NOT NULL AND y.ma20 IS NOT NULL
              AND t.ma5 > t.ma20
              AND y.ma5 <= y.ma20
        """)

        # 데드크로스 count: 당일 ma5 < ma20 AND 전일 ma5 >= ma20
        dead_cross_query = text(f"""
            SELECT COUNT(*) as cnt
            FROM {self.VIEW} t
            INNER JOIN {self.VIEW} y
              ON t.stock_code = y.stock_code
              AND y.trade_date = (
                    SELECT MAX(p.trade_date)
                    FROM {self.VIEW} p
                    WHERE p.stock_code = t.stock_code
                      AND p.trade_date < t.trade_date
              )
            WHERE t.stock_name = :stock_name
              AND t.trade_date BETWEEN :start_date AND :end_date
              AND t.ma5 IS NOT NULL AND t.ma20 IS NOT NULL
              AND y.ma5 IS NOT NULL AND y.ma20 IS NOT NULL
              AND t.ma5 < t.ma20
              AND y.ma5 >= y.ma20
        """)

        result = {
            "stock_name": stock_name,
            "start_date": start_date,
            "end_date": end_date,
            "golden_cross_count": 0,
            "dead_cross_count": 0,
            "total_count": 0,
        }

        if signal_type in ("GOLDEN_CROSS", "CROSS_INTEGRATED"):
            gc_result = self.session.execute(golden_cross_query, params).fetchone()
            result["golden_cross_count"] = gc_result[0] if gc_result else 0

        if signal_type in ("DEAD_CROSS", "CROSS_INTEGRATED"):
            dc_result = self.session.execute(dead_cross_query, params).fetchone()
            result["dead_cross_count"] = dc_result[0] if dc_result else 0

        result["total_count"] = result["golden_cross_count"] + result["dead_cross_count"]

        return result

    def get_cross_stocks_in_range(
        self,
        start_date: str,
        end_date: str,
        signal_type: str = "DEAD_CROSS",
        market: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return distinct stocks with a cross signal inside a date range."""
        params: Dict[str, Any] = {"start_date": start_date, "end_date": end_date}
        market_condition = " AND t.market = :market" if market else ""
        if market:
            params["market"] = market
        if signal_type == "GOLDEN_CROSS":
            direction_condition = "t.ma5 > t.ma20 AND y.ma5 <= y.ma20"
        else:
            direction_condition = "t.ma5 < t.ma20 AND y.ma5 >= y.ma20"
        query = text(f"""
            SELECT DISTINCT t.stock_name, t.stock_code, t.market
            FROM {self.VIEW} t
            INNER JOIN {self.VIEW} y
              ON t.stock_code = y.stock_code
              AND y.trade_date = (
                    SELECT MAX(p.trade_date)
                    FROM {self.VIEW} p
                    WHERE p.stock_code = t.stock_code
                      AND p.trade_date < t.trade_date
              )
            WHERE t.trade_date BETWEEN :start_date AND :end_date
              {market_condition}
              AND t.ma5 IS NOT NULL AND t.ma20 IS NOT NULL
              AND y.ma5 IS NOT NULL AND y.ma20 IS NOT NULL
              AND {direction_condition}
            ORDER BY t.stock_name
        """)
        results = self.session.execute(query, params).fetchall()
        return [dict(row._mapping) for row in results]

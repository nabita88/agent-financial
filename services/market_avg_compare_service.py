"""
Market Average Comparison Service

시장 평균 비교 서비스 (Task 8용)

원칙:
- Repository는 thin (DB Access만)
- 비즈니스 로직은 Service에서 수행
- 시장 평균 = 동일 market(KOSPI/KOSDAQ)의 전체 종목 등락률 평균

입력:
- stock_name (or stock_code)
- trade_date
- market_hint (optional)

출력:
- 예/아니오 + 비교식 ("+x.xx% > 시장평균 +y.yy%")
"""
from typing import Dict, Any, Optional
from dataclasses import dataclass
from database.connection import get_db_session
from database.repository import (
    StockDailyViewRepository,
    StockPeerGroupsRepository,
)


@dataclass
class MarketAvgCompareResult:
    """시장 평균 비교 결과"""
    success: bool
    error: Optional[str] = None
    error_type: Optional[str] = None
    latest_available_date: Optional[str] = None

    # 종목 정보
    stock_name: Optional[str] = None
    stock_code: Optional[str] = None
    market: Optional[str] = None
    trade_date: Optional[str] = None

    # 비교 결과
    stock_change_rate: Optional[float] = None
    market_avg_change_rate: Optional[float] = None
    is_higher: Optional[bool] = None
    difference: Optional[float] = None

    # 메타 정보 (디버그/추적용)
    n_stocks_used: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for state/trace"""
        return {
            "success": self.success,
            "error": self.error,
            "error_type": self.error_type,
            "latest_available_date": self.latest_available_date,
            "stock_name": self.stock_name,
            "stock_code": self.stock_code,
            "market": self.market,
            "trade_date": self.trade_date,
            "stock_change_rate": self.stock_change_rate,
            "market_avg_change_rate": self.market_avg_change_rate,
            "is_higher": self.is_higher,
            "difference": self.difference,
            "n_stocks_used": self.n_stocks_used,
        }


class MarketAvgCompareService:
    """
    시장 평균 비교 서비스

    Flow:
    1. 종목 식별 (stock_peer_groups에서 stock_code/market 추출)
    2. 종목 등락률 조회 (DB에서 change_rate)
    3. 동일 시장 평균 계산 (같은 market의 종목들)
    4. 비교 및 결과 반환

    Usage:
        service = MarketAvgCompareService()
        result = service.compare("셀트리온", "2025-06-18")
        if result.success:
            print(result.is_higher)  # True or False
    """

    # 시장 평균 계산에 필요한 최소 종목 수
    MIN_STOCKS_FOR_AVERAGE = 10

    def compare(
        self,
        stock_name: str,
        trade_date: str,
        market_hint: Optional[str] = None
    ) -> MarketAvgCompareResult:
        """
        종목 등락률 vs 시장 평균 비교

        Args:
            stock_name: 종목명 (정규화된 이름 또는 alias)
            trade_date: 비교 기준일 (YYYY-MM-DD)
            market_hint: 시장 힌트 (KOSPI/KOSDAQ, optional)

        Returns:
            MarketAvgCompareResult: 비교 결과
        """
        with get_db_session() as session:
            view_repo = StockDailyViewRepository(session)
            peer_repo = StockPeerGroupsRepository(session)

            # =====================================================================
            # Step A: 종목 식별 (stock_peer_groups SSOT)
            # =====================================================================
            stock_master = peer_repo.get_by_stock_name(stock_name)
            if not stock_master:
                return MarketAvgCompareResult(
                    success=False,
                    error=f"종목을 찾을 수 없습니다: {stock_name}",
                    stock_name=stock_name,
                    trade_date=trade_date,
                )

            stock_code = stock_master.get("stock_code")
            market = market_hint or stock_master.get("market")

            if not market:
                return MarketAvgCompareResult(
                    success=False,
                    error=f"{stock_name}의 시장 정보를 찾을 수 없습니다.",
                    stock_name=stock_name,
                    stock_code=stock_code,
                    trade_date=trade_date,
                )

            # =====================================================================
            # Step B: 종목 등락률 조회
            # =====================================================================
            stock_data = view_repo.get_stock_by_date(stock_name, trade_date)
            if not stock_data:
                return MarketAvgCompareResult(
                    success=False,
                    error=f"{stock_name}의 {trade_date} 데이터를 찾을 수 없습니다.",
                    error_type="NO_DATA",
                    latest_available_date=(
                        view_repo.get_latest_trade_date(stock_name=stock_name)
                        or view_repo.get_latest_trade_date()
                    ),
                    stock_name=stock_name,
                    stock_code=stock_code,
                    market=market,
                    trade_date=trade_date,
                )

            stock_change_rate = stock_data.get("change_rate")
            if stock_change_rate is None:
                # 등락률이 NULL이면 계산 시도 (전일 대비)
                stock_change_rate = self._calculate_change_rate(
                    session, stock_code, trade_date, stock_data.get("close_price")
                )
                if stock_change_rate is None:
                    return MarketAvgCompareResult(
                        success=False,
                        error=f"{stock_name}의 등락률 데이터가 없습니다.",
                        stock_name=stock_name,
                        stock_code=stock_code,
                        market=market,
                        trade_date=trade_date,
                    )

            # =====================================================================
            # Step C: 동일 시장 평균 계산
            # =====================================================================
            market_avg_result = self._calculate_market_average(
                session, market, trade_date
            )

            if market_avg_result.get("error"):
                return MarketAvgCompareResult(
                    success=False,
                    error=market_avg_result["error"],
                    stock_name=stock_name,
                    stock_code=stock_code,
                    market=market,
                    trade_date=trade_date,
                    stock_change_rate=float(stock_change_rate),
                )

            market_avg = market_avg_result["avg_change_rate"]
            n_stocks_used = market_avg_result["n_stocks"]

            # =====================================================================
            # Step D: 비교
            # =====================================================================
            is_higher = float(stock_change_rate) > market_avg
            difference = float(stock_change_rate) - market_avg

            return MarketAvgCompareResult(
                success=True,
                stock_name=stock_name,
                stock_code=stock_code,
                market=market,
                trade_date=trade_date,
                stock_change_rate=round(float(stock_change_rate), 2),
                market_avg_change_rate=round(market_avg, 2),
                is_higher=is_higher,
                difference=round(difference, 2),
                n_stocks_used=n_stocks_used,
            )

    def _calculate_market_average(
        self,
        session,
        market: str,
        trade_date: str
    ) -> Dict[str, Any]:
        """
        동일 시장 종목들의 평균 등락률 계산

        Args:
            session: DB session
            market: 시장 (KOSPI/KOSDAQ)
            trade_date: 기준일

        Returns:
            {"avg_change_rate": float, "n_stocks": int} or {"error": str}
        """
        from sqlalchemy import text

        # 동일 시장의 모든 종목 등락률 조회 (NULL 제외)
        query = text("""
            SELECT AVG(change_rate) as avg_change_rate, COUNT(*) as n_stocks
            FROM v_stock_daily
            WHERE trade_date = :trade_date
              AND market = :market
              AND change_rate IS NOT NULL
        """)
        result = session.execute(
            query, {"trade_date": trade_date, "market": market}
        ).fetchone()

        if not result or result[0] is None:
            return {
                "error": f"{trade_date}의 {market} 시장 평균 데이터를 찾을 수 없습니다."
            }

        avg_change_rate = float(result[0])
        n_stocks = int(result[1])

        # 최소 종목 수 검증
        if n_stocks < self.MIN_STOCKS_FOR_AVERAGE:
            return {
                "error": f"시장 평균 계산에 필요한 종목 수가 부족합니다 ({n_stocks} < {self.MIN_STOCKS_FOR_AVERAGE})."
            }

        return {
            "avg_change_rate": avg_change_rate,
            "n_stocks": n_stocks,
        }

    def _calculate_change_rate(
        self,
        session,
        stock_code: str,
        trade_date: str,
        current_close: Optional[int]
    ) -> Optional[float]:
        """
        등락률 계산 (DB에 없을 때 폴백)

        등락률 = (당일 종가 - 전일 종가) / 전일 종가 * 100

        Returns:
            등락률 (%) 또는 None
        """
        if not current_close:
            return None

        from sqlalchemy import text
        from datetime import datetime, timedelta

        # 전일 데이터 조회
        dt = datetime.strptime(trade_date, "%Y-%m-%d")
        prev_date = (dt - timedelta(days=1)).strftime("%Y-%m-%d")

        query = text("""
            SELECT close_price
            FROM stock_daily_prices
            WHERE stock_code = :stock_code AND trade_date = :prev_date
        """)
        result = session.execute(
            query, {"stock_code": stock_code, "prev_date": prev_date}
        ).fetchone()

        if not result or not result[0]:
            return None

        prev_close = result[0]
        if prev_close == 0:
            return None

        change_rate = ((current_close - prev_close) / prev_close) * 100
        return round(change_rate, 4)

    def format_result(self, result: MarketAvgCompareResult) -> Dict[str, str]:
        """
        결과를 사용자 친화적 포맷으로 변환

        Output format:
            - answer: "예 (+1.50% > 시장평균 +0.65%)" or "아니오 (+0.31% < 시장평균 +0.65%)"
            - result: "셀트리온의 2025-06-18 등락률(+0.31%)이 시장 평균(+0.65%)보다 낮습니다."

        Returns:
            {"answer": str, "result": str}
        """
        if not result.success:
            return {
                "answer": "비교 실패",
                "result": result.error or "알 수 없는 오류",
            }

        stock_formatted = f"{result.stock_change_rate:+.2f}%"
        market_formatted = f"{result.market_avg_change_rate:+.2f}%"

        if result.is_higher:
            answer = f"예 ({stock_formatted} > 시장평균 {market_formatted})"
            result_text = (
                f"{result.stock_name}의 {result.trade_date} 등락률({stock_formatted})이 "
                f"시장 평균({market_formatted})보다 높습니다."
            )
        else:
            answer = f"아니오 ({stock_formatted} < 시장평균 {market_formatted})"
            result_text = (
                f"{result.stock_name}의 {result.trade_date} 등락률({stock_formatted})이 "
                f"시장 평균({market_formatted})보다 낮습니다."
            )

        return {
            "answer": answer,
            "result": result_text,
        }


# 싱글톤 인스턴스
_service_instance: Optional[MarketAvgCompareService] = None


def get_market_avg_compare_service() -> MarketAvgCompareService:
    """MarketAvgCompareService 싱글톤 팩토리"""
    global _service_instance
    if _service_instance is None:
        _service_instance = MarketAvgCompareService()
    return _service_instance


def compare_stock_vs_market_avg(
    stock_name: str,
    trade_date: str,
    market_hint: Optional[str] = None
) -> MarketAvgCompareResult:
    """
    시장 평균 비교 편의 함수

    Args:
        stock_name: 종목명
        trade_date: 비교 기준일
        market_hint: 시장 힌트 (optional)

    Returns:
        MarketAvgCompareResult: 비교 결과
    """
    service = get_market_avg_compare_service()
    return service.compare(stock_name, trade_date, market_hint)

"""Create a small synthetic SQLite database for local/offline demonstrations.

The production-like Docker path uses MariaDB. This module exists so the API can
also be exercised without Docker, network access, or a database server.
The data below is synthetic and must not be treated as current market data.
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path
from typing import Iterable, Sequence

DEFAULT_PATH = Path(__file__).with_name("demo.sqlite3")

SCHEMA = """
DROP VIEW IF EXISTS v_stock_daily;
DROP TABLE IF EXISTS stock_indicators_daily;
DROP TABLE IF EXISTS stock_daily_prices;
DROP TABLE IF EXISTS market_indices;
DROP TABLE IF EXISTS stock_peer_groups;

CREATE TABLE stock_peer_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code TEXT NOT NULL UNIQUE,
    stock_name TEXT NOT NULL,
    create_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    market TEXT NOT NULL,
    sector TEXT,
    industry_code TEXT,
    close_price INTEGER NOT NULL,
    market_cap INTEGER,
    market_cap_grade TEXT,
    peer_group TEXT,
    corp_code TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE stock_daily_prices (
    stock_code TEXT NOT NULL,
    stock_name TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open_price INTEGER,
    high_price INTEGER,
    low_price INTEGER,
    close_price INTEGER NOT NULL,
    volume INTEGER NOT NULL,
    change_rate REAL,
    PRIMARY KEY (stock_code, trade_date)
);

CREATE TABLE stock_indicators_daily (
    stock_code TEXT NOT NULL,
    stock_name TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    volume_change_pct REAL,
    rsi REAL,
    ma5 REAL,
    ma20 REAL,
    ma60 REAL,
    bollinger_upper REAL,
    bollinger_middle REAL,
    bollinger_lower REAL,
    volume_ma20 INTEGER,
    PRIMARY KEY (stock_code, trade_date)
);

CREATE TABLE market_indices (
    index_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    close_value REAL NOT NULL,
    change_rate REAL,
    PRIMARY KEY (index_code, trade_date)
);

CREATE VIEW v_stock_daily AS
SELECT
    p.stock_code,
    p.stock_name,
    p.trade_date,
    p.open_price,
    p.high_price,
    p.low_price,
    p.close_price,
    p.volume,
    p.change_rate,
    g.market,
    g.sector,
    g.industry_code,
    g.market_cap,
    g.market_cap_grade,
    g.peer_group,
    i.volume_change_pct,
    i.rsi,
    i.ma5,
    i.ma20,
    i.ma60,
    i.bollinger_upper,
    i.bollinger_middle,
    i.bollinger_lower,
    i.volume_ma20
FROM stock_daily_prices AS p
LEFT JOIN stock_peer_groups AS g ON p.stock_code = g.stock_code
LEFT JOIN stock_indicators_daily AS i
  ON p.stock_code = i.stock_code AND p.trade_date = i.trade_date;
"""

STOCKS: Sequence[tuple] = (
    ("005930", "삼성전자", "1975-06-11", "9999-12-31", "KOSPI", "전기전자", "261", 72200, 430_000_000_000_000, "대형주", "반도체", "00126380"),
    ("000660", "SK하이닉스", "1996-12-26", "9999-12-31", "KOSPI", "전기전자", "261", 140000, 100_000_000_000_000, "대형주", "반도체", "00164779"),
    ("035420", "NAVER", "2002-10-29", "9999-12-31", "KOSPI", "서비스업", "631", 217000, 35_000_000_000_000, "대형주", "인터넷", "00266961"),
    ("035720", "카카오", "2017-07-10", "9999-12-31", "KOSPI", "서비스업", "631", 54500, 23_000_000_000_000, "대형주", "인터넷", "00258801"),
    ("373220", "LG에너지솔루션", "2022-01-27", "9999-12-31", "KOSPI", "전기전자", "282", 412000, 96_000_000_000_000, "대형주", "이차전지", "01515323"),
    ("068270", "셀트리온", "2018-02-09", "9999-12-31", "KOSPI", "의약품", "212", 197000, 40_000_000_000_000, "대형주", "바이오", "00413046"),
    ("214450", "파마리서치", "2015-07-24", "9999-12-31", "KOSDAQ", "제약", "212", 165000, 1_600_000_000_000, "중형주", "바이오", "01052774"),
    ("034020", "두산에너빌리티", "2000-10-25", "9999-12-31", "KOSPI", "기계", "281", 19800, 12_000_000_000_000, "중형주", "에너지", "00159616"),
    ("900001", "데모테크", "2020-01-02", "9999-12-31", "KOSPI", "전기전자", "260", 30300, 3_000_000_000_000, "중형주", "데모", None),
    ("900002", "데모바이오", "2020-01-02", "9999-12-31", "KOSPI", "의약품", "210", 47500, 2_500_000_000_000, "중형주", "데모", None),
    ("900003", "데모소재", "2020-01-02", "9999-12-31", "KOSPI", "화학", "200", 82800, 5_000_000_000_000, "중형주", "데모", None),
)

# Additional synthetic KOSDAQ constituents make the market-average comparison
# demonstrable without weakening the production rule that requires at least
# ten observations.  The names intentionally carry a ``데모`` prefix so they
# cannot be mistaken for live market data.
_KOSDAQ_DEMO_STOCKS: Sequence[tuple] = tuple(
    (
        f"91{index:04d}",
        f"코스닥데모{index:02d}",
        "2020-01-02",
        "9999-12-31",
        "KOSDAQ",
        "데모업종",
        "999",
        20_000 + index * 1_000,
        900_000_000_000 - index * 40_000_000_000,
        "중형주" if index <= 4 else "소형주",
        "데모",
        None,
    )
    for index in range(1, 10)
)
STOCKS = tuple(STOCKS) + tuple(_KOSDAQ_DEMO_STOCKS)

PRICES: Sequence[tuple] = (
    ("005930", "삼성전자", "2025-12-11", 71000, 72200, 70500, 71800, 15_200_000, 1.13),
    ("000660", "SK하이닉스", "2025-12-11", 132000, 137000, 131000, 136000, 3_500_000, 3.03),
    ("035420", "NAVER", "2025-12-11", 208000, 211000, 203000, 205000, 1_000_000, -1.44),
    ("035720", "카카오", "2025-12-11", 50000, 51000, 49200, 50500, 2_600_000, 1.00),
    ("373220", "LG에너지솔루션", "2025-12-11", 400000, 412000, 398000, 408000, 320000, 2.00),
    ("068270", "셀트리온", "2025-12-11", 180000, 184000, 178000, 182000, 680000, 1.11),
    ("214450", "파마리서치", "2025-12-11", 148000, 153000, 146000, 151000, 360000, 2.03),
    ("034020", "두산에너빌리티", "2025-12-11", 17800, 18400, 17600, 18200, 6_200_000, 2.25),
    ("900001", "데모테크", "2025-12-11", 29800, 30200, 29600, 30000, 410000, 0.67),
    ("900002", "데모바이오", "2025-12-11", 47500, 48600, 47200, 48000, 330000, 1.05),
    ("900003", "데모소재", "2025-12-11", 81000, 82500, 80800, 82000, 270000, 1.23),
    ("005930", "삼성전자", "2025-12-12", 72000, 72800, 71200, 72200, 18_500_000, 0.56),
    ("000660", "SK하이닉스", "2025-12-12", 137000, 141000, 135000, 140000, 9_800_000, 2.94),
    ("035420", "NAVER", "2025-12-12", 205000, 219000, 204000, 217000, 3_500_000, 5.85),
    ("035720", "카카오", "2025-12-12", 50500, 54800, 50200, 54500, 8_800_000, 7.92),
    ("373220", "LG에너지솔루션", "2025-12-12", 408000, 418000, 401000, 412000, 920000, 0.98),
    ("068270", "셀트리온", "2025-12-12", 182000, 198000, 181000, 197000, 2_300_000, 8.24),
    ("214450", "파마리서치", "2025-12-12", 151000, 166000, 150000, 165000, 1_600_000, 9.27),
    ("034020", "두산에너빌리티", "2025-12-12", 18200, 20000, 18000, 19800, 21_000_000, 8.79),
    ("900001", "데모테크", "2025-12-12", 30000, 30600, 29900, 30300, 430000, 1.00),
    ("900002", "데모바이오", "2025-12-12", 48000, 48200, 47000, 47500, 350000, -1.04),
    ("900003", "데모소재", "2025-12-12", 82000, 83500, 81800, 82800, 290000, 0.98),
)

INDICATORS: Sequence[tuple] = (
    # 12/11 -> 12/12에서 삼성전자는 골든크로스, NAVER는 데드크로스가
    # 발생하도록 synthetic 이동평균을 구성했다.
    ("005930", "삼성전자", "2025-12-11", 4.8, 61.0, 69900, 70000, 68300, 73000, 70000, 67000, 15_200_000),
    ("000660", "SK하이닉스", "2025-12-11", 12.9, 71.0, 132500, 130000, 121000, 140000, 130000, 120000, 3_400_000),
    ("035420", "NAVER", "2025-12-11", 11.1, 37.0, 210000, 209000, 214000, 221000, 209000, 197000, 1_080_000),
    ("035720", "카카오", "2025-12-11", 8.3, 59.0, 49800, 49200, 48200, 52300, 49200, 46100, 2_550_000),
    ("373220", "LG에너지솔루션", "2025-12-11", 14.3, 56.0, 401000, 403000, 409000, 427000, 403000, 379000, 305000),
    ("068270", "셀트리온", "2025-12-11", 6.3, 49.0, 180000, 181500, 183000, 193500, 181500, 169500, 690000),
    ("214450", "파마리서치", "2025-12-11", 12.5, 65.0, 148000, 144000, 139000, 156000, 144000, 132000, 350000),
    ("034020", "두산에너빌리티", "2025-12-11", 21.6, 64.0, 17850, 17500, 17000, 18500, 17500, 16500, 5_700_000),
    ("900001", "데모테크", "2025-12-11", 3.0, 45.0, 29900, 29700, 29200, 30600, 29700, 28800, 400000),
    ("900002", "데모바이오", "2025-12-11", 2.0, 52.0, 47800, 47400, 46600, 49200, 47400, 45600, 320000),
    ("900003", "데모소재", "2025-12-11", 4.0, 60.0, 81500, 80600, 79000, 83800, 80600, 77400, 260000),
    ("005930", "삼성전자", "2025-12-12", 21.7, 64.0, 71300, 70200, 68600, 73300, 70200, 67100, 15_500_000),
    ("000660", "SK하이닉스", "2025-12-12", 180.0, 78.0, 136500, 131000, 122000, 142000, 131000, 120000, 3_500_000),
    ("035420", "NAVER", "2025-12-12", 250.0, 54.0, 207000, 208000, 213000, 222000, 208000, 194000, 1_100_000),
    ("035720", "카카오", "2025-12-12", 238.5, 76.0, 51000, 49500, 48300, 53000, 49500, 46000, 2_600_000),
    ("373220", "LG에너지솔루션", "2025-12-12", 187.5, 58.0, 404000, 403500, 408000, 428000, 403500, 379000, 310000),
    ("068270", "셀트리온", "2025-12-12", 238.2, 73.0, 184500, 182000, 182500, 194500, 182000, 169500, 700000),
    ("214450", "파마리서치", "2025-12-12", 344.4, 79.0, 153000, 145000, 140000, 158000, 145000, 132000, 360000),
    ("034020", "두산에너빌리티", "2025-12-12", 238.7, 75.0, 18300, 17600, 17100, 18700, 17600, 16500, 5_900_000),
    ("900001", "데모테크", "2025-12-12", 4.9, 48.0, 30100, 29800, 29300, 30700, 29800, 28900, 405000),
    ("900002", "데모바이오", "2025-12-12", 6.1, 49.0, 47700, 47500, 46700, 49300, 47500, 45700, 325000),
    ("900003", "데모소재", "2025-12-12", 7.4, 62.0, 81900, 80800, 79200, 84000, 80800, 77600, 265000),
)

INDICES: Sequence[tuple] = (
    ("KOSPI", "2025-12-10", 2850.00, 0.80),
    ("KOSDAQ", "2025-12-10", 850.00, 0.55),
    ("KOSPI", "2025-12-11", 2865.00, 0.53),
    ("KOSDAQ", "2025-12-11", 856.00, 0.71),
    ("KOSPI", "2025-12-12", 2880.00, 0.52),
    ("KOSDAQ", "2025-12-12", 865.00, 1.05),
)


def _build_earliest_demo_rows() -> tuple[tuple, tuple]:
    """Create 2025-12-10 rows for every original 12/11 constituent."""
    price_rows = []
    indicator_rows = []
    price_1211 = {row[0]: row for row in PRICES if row[2] == "2025-12-11"}
    indicator_1211 = {row[0]: row for row in INDICATORS if row[2] == "2025-12-11"}
    for stock_code, row in price_1211.items():
        close_1211 = int(row[6])
        close_1210 = max(1, int(round(close_1211 / (1 + float(row[8]) / 100))))
        price_rows.append(
            (
                stock_code,
                row[1],
                "2025-12-10",
                close_1210,
                max(close_1210, int(row[3])),
                min(close_1210, int(row[5])),
                close_1210,
                max(1, int(int(row[7]) * 0.92)),
                0.50,
            )
        )
        indicator = indicator_1211.get(stock_code)
        if indicator:
            indicator_rows.append(
                (
                    stock_code,
                    indicator[1],
                    "2025-12-10",
                    0.0,
                    max(0.0, float(indicator[4]) - 3.0),
                    float(indicator[5]) - 200.0,
                    float(indicator[6]),
                    float(indicator[7]),
                    float(indicator[8]),
                    float(indicator[9]),
                    float(indicator[10]),
                    max(1, int(indicator[11])),
                )
            )
    return tuple(price_rows), tuple(indicator_rows)


def _build_kosdaq_demo_rows() -> tuple[tuple, tuple]:
    """Create three trading days for the synthetic KOSDAQ constituents."""
    rates_1212 = (-1.20, 0.30, 1.10, 2.00, 3.20, -0.80, 0.70, 1.80, 2.60)
    price_rows = []
    indicator_rows = []
    for index, stock in enumerate(_KOSDAQ_DEMO_STOCKS, start=1):
        code, name = stock[0], stock[1]
        close_1212 = int(stock[7])
        rate_1212 = rates_1212[index - 1]
        close_1211 = int(round(close_1212 / (1 + rate_1212 / 100)))
        close_1210 = int(round(close_1211 / 1.005))
        daily = (
            ("2025-12-10", close_1210, 0.50),
            ("2025-12-11", close_1211, 0.50),
            ("2025-12-12", close_1212, rate_1212),
        )
        for day_offset, (trade_date, close_price, change_rate) in enumerate(daily):
            volume = 210_000 + index * 17_000 + day_offset * 9_000
            price_rows.append(
                (
                    code,
                    name,
                    trade_date,
                    close_price - 120,
                    close_price + 240,
                    close_price - 300,
                    close_price,
                    volume,
                    change_rate,
                )
            )
            ma20 = float(close_price - 150)
            ma5 = float(close_price - 100)
            indicator_rows.append(
                (
                    code,
                    name,
                    trade_date,
                    5.0 + index,
                    42.0 + index,
                    ma5,
                    ma20,
                    float(close_price - 500),
                    float(close_price + 900),
                    ma20,
                    float(close_price - 1_200),
                    max(1, volume - 12_000),
                )
            )
    return tuple(price_rows), tuple(indicator_rows)


_EARLIEST_PRICES, _EARLIEST_INDICATORS = _build_earliest_demo_rows()
_KOSDAQ_PRICES, _KOSDAQ_INDICATORS = _build_kosdaq_demo_rows()
PRICES = tuple(_EARLIEST_PRICES) + tuple(PRICES) + tuple(_KOSDAQ_PRICES)
INDICATORS = tuple(_EARLIEST_INDICATORS) + tuple(INDICATORS) + tuple(_KOSDAQ_INDICATORS)


def _executemany(connection: sqlite3.Connection, sql: str, rows: Iterable[tuple]) -> None:
    connection.executemany(sql, list(rows))


def initialize_sqlite_demo(path: Path | str = DEFAULT_PATH, *, force: bool = True) -> Path:
    """Create and seed the SQLite demo database, returning the resolved path."""
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not force:
        return destination

    connection = sqlite3.connect(destination)
    try:
        connection.executescript(SCHEMA)
        _executemany(
            connection,
            """INSERT INTO stock_peer_groups
               (stock_code, stock_name, create_date, end_date, market, sector,
                industry_code, close_price, market_cap, market_cap_grade,
                peer_group, corp_code)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            STOCKS,
        )
        _executemany(
            connection,
            """INSERT INTO stock_daily_prices
               (stock_code, stock_name, trade_date, open_price, high_price,
                low_price, close_price, volume, change_rate)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            PRICES,
        )
        _executemany(
            connection,
            """INSERT INTO stock_indicators_daily
               (stock_code, stock_name, trade_date, volume_change_pct, rsi,
                ma5, ma20, ma60, bollinger_upper, bollinger_middle,
                bollinger_lower, volume_ma20)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            INDICATORS,
        )
        _executemany(
            connection,
            """INSERT INTO market_indices
               (index_code, trade_date, close_value, change_rate)
               VALUES (?, ?, ?, ?)""",
            INDICES,
        )
        connection.commit()
    finally:
        connection.close()
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="Do not recreate an existing database file.",
    )
    args = parser.parse_args()
    path = initialize_sqlite_demo(args.path, force=not args.keep_existing)
    print(f"SQLite demo database created: {path}")
    print(f"DATABASE_URL=sqlite:///{path.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

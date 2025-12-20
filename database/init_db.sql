-- ==============================================================================
-- Stock Query System - Database Schema
-- Public MariaDB schema for the finance query Repository
-- ==============================================================================

-- Drop existing objects if they exist (for clean re-creation)
DROP VIEW IF EXISTS v_stock_daily;
DROP TABLE IF EXISTS stock_indicators_daily;
DROP TABLE IF EXISTS stock_daily_prices;
DROP TABLE IF EXISTS market_indices;
DROP TABLE IF EXISTS stock_peer_groups;

-- ==============================================================================
-- 1.1 stock_peer_groups (Main Table)
-- ==============================================================================
CREATE TABLE IF NOT EXISTS stock_peer_groups (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    stock_code VARCHAR(20) NOT NULL COMMENT '종목코드',
    stock_name VARCHAR(100) NOT NULL COMMENT '종목명',
    create_date DATE NOT NULL COMMENT '상장일',
    end_date DATE NOT NULL COMMENT '종료일',
    market VARCHAR(10) NOT NULL COMMENT 'KOSPI/KOSDAQ',
    sector VARCHAR(100) COMMENT '업종',
    industry_code VARCHAR(20) COMMENT '산업코드',
    close_price INT NOT NULL COMMENT '종가',
    market_cap BIGINT COMMENT '시가총액',
    market_cap_grade VARCHAR(10) COMMENT '시총 등급',
    peer_group VARCHAR(50) COMMENT '피어그룹',
    corp_code VARCHAR(8) NULL COMMENT 'DART 법인코드(8자리)',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    UNIQUE KEY uk_stock_code (stock_code),
    INDEX idx_name (stock_name),
    INDEX idx_market (market),
    INDEX idx_corp_code (corp_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ==============================================================================
-- 1.2 stock_daily_prices (Daily Price Data)
-- ==============================================================================
CREATE TABLE IF NOT EXISTS stock_daily_prices (
    stock_code VARCHAR(20) NOT NULL,
    stock_name VARCHAR(100) NOT NULL COMMENT '종목명',
    trade_date DATE NOT NULL,
    open_price INT,
    high_price INT,
    low_price INT,
    close_price INT NOT NULL,
    volume BIGINT NOT NULL,
    change_rate DECIMAL(10,4) NULL COMMENT '일일 등락률(%)',

    PRIMARY KEY (stock_code, trade_date),
    INDEX idx_date (trade_date),
    INDEX idx_date_volume (trade_date, volume DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ==============================================================================
-- 1.3 stock_indicators_daily (Technical Indicators)
-- ==============================================================================
CREATE TABLE IF NOT EXISTS stock_indicators_daily (
    stock_code VARCHAR(20) NOT NULL,
    stock_name VARCHAR(100) NOT NULL COMMENT '종목명',
    trade_date DATE NOT NULL,
    volume_change_pct DECIMAL(10,2) COMMENT '전일대비 거래량 변화율 (%)',

    -- Technical Indicators
    rsi DECIMAL(10,2) COMMENT 'RSI (14일 기준)',
    ma5 DECIMAL(15,2) COMMENT '5일 이동평균',
    ma20 DECIMAL(15,2) COMMENT '20일 이동평균',
    ma60 DECIMAL(15,2) COMMENT '60일 이동평균',
    bollinger_upper DECIMAL(15,2) COMMENT '볼린저밴드 상단',
    bollinger_middle DECIMAL(15,2) COMMENT '볼린저밴드 중심 (=MA20)',
    bollinger_lower DECIMAL(15,2) COMMENT '볼린저밴드 하단',
    volume_ma20 BIGINT COMMENT '거래량 20일 이동평균',

    PRIMARY KEY (stock_code, trade_date),
    INDEX idx_date (trade_date),
    INDEX idx_date_vol_change (trade_date, volume_change_pct),
    INDEX idx_date_rsi (trade_date, rsi)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ==============================================================================
-- 1.4 market_indices (Market Index Data)
-- ==============================================================================
CREATE TABLE IF NOT EXISTS market_indices (
    index_code VARCHAR(20) NOT NULL COMMENT 'KOSPI/KOSDAQ',
    trade_date DATE NOT NULL,
    close_value DECIMAL(10,2) NOT NULL COMMENT '종가',
    change_rate DECIMAL(10,2) NULL COMMENT '등락률 (%)',

    PRIMARY KEY (index_code, trade_date),
    INDEX idx_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ==============================================================================
-- 2.1 v_stock_daily (Query View)
-- ==============================================================================
CREATE OR REPLACE VIEW v_stock_daily AS
SELECT
    sdp.stock_code,
    sdp.stock_name,
    sdp.trade_date,
    sdp.open_price,
    sdp.high_price,
    sdp.low_price,
    sdp.close_price,
    sdp.volume,
    sdp.change_rate,
    spg.market,
    spg.sector,
    spg.industry_code,
    spg.market_cap,
    spg.market_cap_grade,
    spg.peer_group,
    sid.volume_change_pct,
    sid.rsi,
    sid.ma5,
    sid.ma20,
    sid.ma60,
    sid.bollinger_upper,
    sid.bollinger_middle,
    sid.bollinger_lower,
    sid.volume_ma20
FROM stock_daily_prices sdp
LEFT JOIN stock_peer_groups spg
    ON sdp.stock_code = spg.stock_code
LEFT JOIN stock_indicators_daily sid
    ON sdp.stock_code = sid.stock_code AND sdp.trade_date = sid.trade_date;

-- nse-public-mcp schema
-- Run as: mysql -u nse_writer -p nse_public < db/schema.sql

-- 1. Stock universe
CREATE TABLE IF NOT EXISTS stock_universe (
    symbol VARCHAR(20) PRIMARY KEY,
    yf_symbol VARCHAR(25) NOT NULL UNIQUE,
    company_name VARCHAR(150),
    sector VARCHAR(50),
    industry VARCHAR(100),
    market_cap BIGINT,
    is_active BOOLEAN DEFAULT TRUE,
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_sector (sector),
    INDEX idx_active (is_active)
) ENGINE=InnoDB;

-- 2. Daily candles (5 years retention)
CREATE TABLE IF NOT EXISTS candles_daily (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    candle_date DATE NOT NULL,
    open DECIMAL(12,2),
    high DECIMAL(12,2),
    low DECIMAL(12,2),
    close DECIMAL(12,2),
    volume BIGINT,
    UNIQUE KEY uq_daily (symbol, candle_date),
    INDEX idx_symbol (symbol),
    INDEX idx_date (candle_date)
) ENGINE=InnoDB;

-- 3. 15-min candles (2 years retention)
CREATE TABLE IF NOT EXISTS candles_15min (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    candle_time DATETIME NOT NULL,
    open DECIMAL(12,2),
    high DECIMAL(12,2),
    low DECIMAL(12,2),
    close DECIMAL(12,2),
    volume BIGINT,
    UNIQUE KEY uq_15min (symbol, candle_time),
    INDEX idx_symbol_time (symbol, candle_time)
) ENGINE=InnoDB;

-- 4. 5-min candles (6 months retention)
CREATE TABLE IF NOT EXISTS candles_5min (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    candle_time DATETIME NOT NULL,
    open DECIMAL(12,2),
    high DECIMAL(12,2),
    low DECIMAL(12,2),
    close DECIMAL(12,2),
    volume BIGINT,
    UNIQUE KEY uq_5min (symbol, candle_time),
    INDEX idx_symbol_time (symbol, candle_time)
) ENGINE=InnoDB;

-- 5. Fetch log (cron job observability)
CREATE TABLE IF NOT EXISTS fetch_log (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    job_type VARCHAR(20),
    timeframe VARCHAR(10),
    symbols_attempted INT,
    symbols_success INT,
    symbols_failed INT,
    error_summary TEXT,
    started_at DATETIME,
    finished_at DATETIME,
    duration_seconds INT
) ENGINE=InnoDB;

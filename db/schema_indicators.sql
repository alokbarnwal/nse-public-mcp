-- nse-public-mcp Week 2 — technical indicators table
-- Run as: mysql -u nse_writer -p nse_public < db/schema_indicators.sql
--
-- Storage strategy: keep only the latest 200 rows per (symbol, timeframe).
-- Pruning happens inside indicators/runner.py after each upsert.
-- Total ceiling: 500 stocks * 3 timeframes * 200 rows ≈ 300k rows.

CREATE TABLE IF NOT EXISTS indicators (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,        -- 'daily', '15min', '5min'
    candle_time DATETIME NOT NULL,         -- daily uses 00:00:00

    -- Trend: EMAs
    ema_9   DECIMAL(12,4),
    ema_21  DECIMAL(12,4),
    ema_50  DECIMAL(12,4),
    ema_200 DECIMAL(12,4),

    -- Trend: SMAs
    sma_50  DECIMAL(12,4),
    sma_200 DECIMAL(12,4),

    -- Momentum
    rsi_14 DECIMAL(8,4),

    -- MACD (12,26,9)
    macd        DECIMAL(12,4),
    macd_signal DECIMAL(12,4),
    macd_hist   DECIMAL(12,4),

    -- Volatility: Bollinger Bands (20, 2)
    bb_upper  DECIMAL(12,4),
    bb_middle DECIMAL(12,4),
    bb_lower  DECIMAL(12,4),

    -- Trend strength: ADX
    adx_14   DECIMAL(8,4),
    di_plus  DECIMAL(8,4),
    di_minus DECIMAL(8,4),

    -- Stochastic (14, 3, 3)
    stoch_k DECIMAL(8,4),
    stoch_d DECIMAL(8,4),

    -- Volatility: ATR
    atr_14 DECIMAL(12,4),

    -- Volume: OBV (cumulative)
    obv BIGINT,

    -- Volume-weighted average price (intraday only — NULL for daily)
    vwap DECIMAL(12,4),

    UNIQUE KEY uq_indicator (symbol, timeframe, candle_time),
    INDEX idx_symbol_tf (symbol, timeframe),
    INDEX idx_time (candle_time)
) ENGINE=InnoDB;

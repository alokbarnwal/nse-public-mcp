-- nse-public-mcp Week 3 — price-action layer
-- Run as: mysql -u nse_writer -p nse_public < db/schema_price_action.sql
--
-- 9 tables. UPSERT-on-natural-key for level/structure tables (latest-only);
-- append-with-prune-to-newest-N for event tables. NaN→NULL coercion happens
-- in price_action.persist before bulk_upsert.

-- 1. Support & resistance levels (pivots + historical S/R, latest-only per level_type)
CREATE TABLE IF NOT EXISTS support_resistance (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    level_type VARCHAR(20) NOT NULL,        -- PIVOT_PP, PIVOT_R1..R3, PIVOT_S1..S3, HISTORICAL_R, HISTORICAL_S
    price DECIMAL(12,4) NOT NULL,
    strength INT DEFAULT 0,                 -- pivots = 0; historical = touch count
    last_tested DATETIME NULL,
    status VARCHAR(10) NULL,                -- ACTIVE / BROKEN; NULL for pivots
    created_at DATETIME NOT NULL,
    UNIQUE KEY uq_sr (symbol, timeframe, level_type, price),
    INDEX idx_sr_symbol_tf (symbol, timeframe)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
-- NB: persist uses DELETE-then-INSERT in one transaction so each run replaces
-- the entire (symbol, timeframe) set — pivot prices shifting day-to-day and
-- variable historical-level counts both work cleanly under that model.

-- 2. Demand / supply zones (DBR / RBR / RBD / DBD bases)
CREATE TABLE IF NOT EXISTS demand_supply_zones (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    zone_type VARCHAR(10) NOT NULL,         -- DEMAND, SUPPLY
    pattern VARCHAR(10) NOT NULL,           -- DBR, RBR, RBD, DBD
    price_low DECIMAL(12,4) NOT NULL,
    price_high DECIMAL(12,4) NOT NULL,
    strength INT DEFAULT 0,
    location VARCHAR(10) NULL,              -- WHOLESALE, RETAIL, FAIR
    is_fresh BOOLEAN DEFAULT TRUE,
    created_at DATETIME NOT NULL,
    last_tested DATETIME NULL,
    status VARCHAR(10) DEFAULT 'ACTIVE',    -- ACTIVE, BROKEN
    UNIQUE KEY uq_zone (symbol, timeframe, zone_type, price_low, price_high),
    INDEX idx_zone_symbol_tf_status (symbol, timeframe, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 3. Candlestick patterns (one row per detected pattern at a given candle_time)
CREATE TABLE IF NOT EXISTS candle_patterns (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    candle_time DATETIME NOT NULL,
    pattern_name VARCHAR(40) NOT NULL,
    direction VARCHAR(10) NULL,             -- BULLISH, BEARISH, NEUTRAL
    strength TINYINT NULL,                  -- 0–100
    at_zone BOOLEAN DEFAULT FALSE,
    volume_backed BOOLEAN DEFAULT FALSE,
    UNIQUE KEY uq_cp (symbol, timeframe, candle_time, pattern_name),
    INDEX idx_cp_symbol_tf_time (symbol, timeframe, candle_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 4. Chart patterns (multi-bar geometric patterns; one row per pattern instance)
CREATE TABLE IF NOT EXISTS chart_patterns (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    pattern_name VARCHAR(40) NOT NULL,
    direction VARCHAR(10) NULL,             -- BULLISH, BEARISH
    start_time DATETIME NOT NULL,
    end_time DATETIME NOT NULL,
    target DECIMAL(12,4) NULL,              -- measured-move price target
    status VARCHAR(10) DEFAULT 'PENDING',   -- PENDING, CONFIRMED, INVALIDATED
    confidence TINYINT NULL,                -- 0–100 heuristic
    UNIQUE KEY uq_chart (symbol, timeframe, pattern_name, start_time, end_time),
    INDEX idx_chart_symbol_tf (symbol, timeframe)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 5. Fibonacci retracement levels (latest swing per direction)
CREATE TABLE IF NOT EXISTS fibonacci_levels (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    direction VARCHAR(10) NOT NULL,         -- UP, DOWN
    swing_high DECIMAL(12,4) NOT NULL,
    swing_low DECIMAL(12,4) NOT NULL,
    swing_high_time DATETIME NOT NULL,
    swing_low_time DATETIME NOT NULL,
    level_236 DECIMAL(12,4),
    level_382 DECIMAL(12,4),
    level_500 DECIMAL(12,4),
    level_618 DECIMAL(12,4),
    level_786 DECIMAL(12,4),
    calculated_at DATETIME NOT NULL,
    UNIQUE KEY uq_fib (symbol, timeframe, direction)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 6. Trend structure (latest HH/HL/LH/LL classification per symbol+tf)
CREATE TABLE IF NOT EXISTS trend_structure (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    structure VARCHAR(10) NOT NULL,         -- UPTREND, DOWNTREND, SIDEWAYS
    last_swing_type VARCHAR(2) NULL,        -- HH, HL, LH, LL
    last_swing_price DECIMAL(12,4) NULL,
    last_swing_time DATETIME NULL,
    calculated_at DATETIME NOT NULL,
    UNIQUE KEY uq_trend (symbol, timeframe)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 7. Breakouts (event log; volume-confirmed close through a known level)
CREATE TABLE IF NOT EXISTS breakouts (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    breakout_type VARCHAR(20) NOT NULL,     -- RESISTANCE_BREAK, SUPPORT_BREAK
    level_broken DECIMAL(12,4) NOT NULL,
    breakout_price DECIMAL(12,4) NOT NULL,
    breakout_time DATETIME NOT NULL,
    volume_ratio DECIMAL(8,2) NULL,         -- breakout vol / 20-bar avg
    status VARCHAR(10) DEFAULT 'ACTIVE',    -- ACTIVE, FAILED, RETESTED
    UNIQUE KEY uq_breakout (symbol, timeframe, breakout_time, level_broken),
    INDEX idx_bo_symbol_tf (symbol, timeframe)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 8. Gaps (daily-only; one row per gap day, status flips OPEN→FILLED)
CREATE TABLE IF NOT EXISTS gaps (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    gap_date DATE NOT NULL,
    gap_type VARCHAR(10) NOT NULL,          -- GAP_UP, GAP_DOWN
    gap_low DECIMAL(12,4) NOT NULL,
    gap_high DECIMAL(12,4) NOT NULL,
    prev_close DECIMAL(12,4) NOT NULL,
    status VARCHAR(10) DEFAULT 'OPEN',      -- OPEN, FILLED
    UNIQUE KEY uq_gap (symbol, gap_date),
    INDEX idx_gap_symbol_status (symbol, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 9. Volume profile (intraday slot averages; 75 slots for 5min, 25 for 15min)
CREATE TABLE IF NOT EXISTS volume_profile (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,         -- 5min, 15min
    time_slot TIME NOT NULL,                -- 09:15:00..15:25:00
    avg_volume BIGINT NOT NULL,
    percentile_rank DECIMAL(6,2) NULL,      -- 0–100 within (symbol, tf)
    calculated_at DATETIME NOT NULL,
    UNIQUE KEY uq_vp (symbol, timeframe, time_slot),
    INDEX idx_vp_symbol_tf (symbol, timeframe)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

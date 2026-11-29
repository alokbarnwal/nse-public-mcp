"""Tests for the 4 read-only MCP tools.

DB access is mocked at the tool-module level — each tool imports
``fetch_one`` / ``fetch_all`` from ``db.connection`` directly, so we patch
those names where they're used. ``symbol_exists`` is patched at the same
level since each tool imports it from ``mcp_server.helpers``.
"""

from __future__ import annotations

import datetime as _dt
import decimal
from unittest.mock import patch

import pytest

from mcp_server.helpers import DISCLAIMER
from mcp_server.tools import compare as compare_tool
from mcp_server.tools import fibonacci as fibonacci_tool
from mcp_server.tools import indicators as indicators_tool
from mcp_server.tools import levels as levels_tool
from mcp_server.tools import market as market_tool
from mcp_server.tools import ohlc as ohlc_tool
from mcp_server.tools import patterns as patterns_tool
from mcp_server.tools import quote as quote_tool
from mcp_server.tools import screener as screener_tool
from mcp_server.tools import volume as volume_tool
from mcp_server.tools import zones as zones_tool


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def D(x: str) -> decimal.Decimal:
    return decimal.Decimal(x)


# --------------------------------------------------------------------------- #
# get_stock_quote
# --------------------------------------------------------------------------- #

def test_quote_valid_symbol_returns_full_payload():
    last_5min = {
        "candle_time": _dt.datetime(2026, 4, 30, 15, 25),
        "open":   D("100.00"),
        "high":   D("102.50"),
        "low":    D("99.10"),
        "close":  D("101.25"),
        "volume": 1500,
    }
    daily_rows = [
        {"candle_date": _dt.date(2026, 4, 30), "close": D("101.25")},
        {"candle_date": _dt.date(2026, 4, 29), "close": D("100.00")},
    ]
    day_agg = {
        "day_high":   D("102.50"),
        "day_low":    D("99.10"),
        "day_volume": 750_000,
    }

    def fetch_one_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_5min" in s and "ORDER BY candle_time DESC" in s and "LIMIT 1" in s:
            return last_5min
        if "MAX(high)" in s:
            return day_agg
        return None

    def fetch_all_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_daily" in s:
            return daily_rows
        return []

    with patch.object(quote_tool, "symbol_exists", return_value=True), \
         patch.object(quote_tool, "fetch_one", side_effect=fetch_one_mock), \
         patch.object(quote_tool, "fetch_all", side_effect=fetch_all_mock):
        out = quote_tool.get_stock_quote("  reliance  ")

    assert out["symbol"] == "RELIANCE"
    assert out["last_price"] == pytest.approx(101.25)
    assert out["prev_close"] == pytest.approx(100.00)
    assert out["change"] == pytest.approx(1.25)
    assert out["change_pct"] == pytest.approx(1.25, rel=1e-3)
    assert out["day_high"] == pytest.approx(102.50)
    assert out["day_low"] == pytest.approx(99.10)
    assert out["volume"] == 750_000
    assert out["disclaimer"] == DISCLAIMER
    assert "as_of" in out


def test_quote_invalid_symbol_returns_error():
    with patch.object(quote_tool, "symbol_exists", return_value=False):
        out = quote_tool.get_stock_quote("BOGUS123")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "BOGUS123"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_ohlc_data
# --------------------------------------------------------------------------- #

def test_ohlc_valid_returns_candles_newest_first():
    rows = [
        {"t": _dt.date(2026, 4, 30), "open": D("100"), "high": D("105"),
         "low": D("99"), "close": D("104"), "volume": 1000},
        {"t": _dt.date(2026, 4, 29), "open": D("98"),  "high": D("101"),
         "low": D("97"), "close": D("100"), "volume": 1200},
    ]

    with patch.object(ohlc_tool, "symbol_exists", return_value=True), \
         patch.object(ohlc_tool, "fetch_all", return_value=rows):
        out = ohlc_tool.get_ohlc_data("infy", "daily", limit=2)

    assert out["symbol"] == "INFY"
    assert out["timeframe"] == "daily"
    assert out["count"] == 2
    assert len(out["candles"]) == 2
    first = out["candles"][0]
    assert first["close"] == pytest.approx(104.0)
    assert first["volume"] == 1000
    assert out["disclaimer"] == DISCLAIMER


def test_ohlc_invalid_symbol_returns_error():
    with patch.object(ohlc_tool, "symbol_exists", return_value=False):
        out = ohlc_tool.get_ohlc_data("nope", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "nope"
    assert out["disclaimer"] == DISCLAIMER


def test_ohlc_invalid_timeframe_returns_error():
    with patch.object(ohlc_tool, "symbol_exists", return_value=True):
        out = ohlc_tool.get_ohlc_data("INFY", "weekly")
    assert out["error"] == "Invalid timeframe"
    assert "valid_timeframes" in out
    assert out["disclaimer"] == DISCLAIMER


def test_ohlc_limit_is_clamped():
    """Caller asks for 100k bars → we silently clamp to MAX_LIMIT."""
    captured: dict = {}

    def fetch_all_mock(sql, params=None):
        captured["params"] = params
        return []

    with patch.object(ohlc_tool, "symbol_exists", return_value=True), \
         patch.object(ohlc_tool, "fetch_all", side_effect=fetch_all_mock):
        ohlc_tool.get_ohlc_data("INFY", "daily", limit=100_000)

    assert captured["params"][1] == ohlc_tool.MAX_LIMIT


# --------------------------------------------------------------------------- #
# get_technical_indicators
# --------------------------------------------------------------------------- #

def test_indicators_valid_returns_all_columns():
    row = {
        "candle_time": _dt.datetime(2026, 4, 30),
        "ema_9": D("100.5"), "ema_21": D("99.0"), "ema_50": D("98.0"), "ema_200": D("95.0"),
        "sma_50": D("98.5"), "sma_200": D("94.0"),
        "rsi_14": D("55.5"),
        "macd": D("0.5"), "macd_signal": D("0.3"), "macd_hist": D("0.2"),
        "bb_upper": D("105"), "bb_middle": D("100"), "bb_lower": D("95"),
        "adx_14": D("25"), "di_plus": D("30"), "di_minus": D("20"),
        "stoch_k": D("60"), "stoch_d": D("55"),
        "atr_14": D("2.5"),
        "obv": 1_000_000,
        "vwap": None,
    }

    with patch.object(indicators_tool, "symbol_exists", return_value=True), \
         patch.object(indicators_tool, "fetch_one", return_value=row):
        out = indicators_tool.get_technical_indicators("tcs", "daily")

    assert out["symbol"] == "TCS"
    assert out["timeframe"] == "daily"
    inds = out["indicators"]
    assert inds["rsi_14"] == pytest.approx(55.5)
    assert inds["ema_200"] == pytest.approx(95.0)
    assert inds["obv"] == 1_000_000
    assert inds["vwap"] is None
    # All 21 indicator columns must be present.
    for col in indicators_tool._INDICATOR_COLUMNS:
        assert col in inds
    assert out["disclaimer"] == DISCLAIMER


def test_indicators_invalid_symbol_returns_error():
    with patch.object(indicators_tool, "symbol_exists", return_value=False):
        out = indicators_tool.get_technical_indicators("zzz", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "zzz"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_support_resistance
# --------------------------------------------------------------------------- #

def test_levels_valid_splits_pivots_and_historical():
    rows = [
        {"level_type": "PIVOT_R1", "price": D("110"), "strength": 0,
         "last_tested": None, "status": None, "created_at": _dt.datetime(2026, 4, 30)},
        {"level_type": "PIVOT_PP", "price": D("100"), "strength": 0,
         "last_tested": None, "status": None, "created_at": _dt.datetime(2026, 4, 30)},
        {"level_type": "PIVOT_S1", "price": D("90"),  "strength": 0,
         "last_tested": None, "status": None, "created_at": _dt.datetime(2026, 4, 30)},
        {"level_type": "HISTORICAL_R", "price": D("115"), "strength": 4,
         "last_tested": _dt.datetime(2026, 4, 28), "status": "ACTIVE",
         "created_at": _dt.datetime(2026, 4, 30)},
        {"level_type": "HISTORICAL_S", "price": D("85"),  "strength": 3,
         "last_tested": _dt.datetime(2026, 4, 25), "status": "ACTIVE",
         "created_at": _dt.datetime(2026, 4, 30)},
    ]
    with patch.object(levels_tool, "symbol_exists", return_value=True), \
         patch.object(levels_tool, "fetch_all", return_value=rows):
        out = levels_tool.get_support_resistance("HDFCBANK", "daily")

    assert out["symbol"] == "HDFCBANK"
    assert out["timeframe"] == "daily"
    assert len(out["pivots"]) == 3
    assert len(out["historical"]) == 2
    assert out["count"] == 5
    assert out["pivots"][0]["level_type"].startswith("PIVOT_")
    assert out["historical"][0]["strength"] == 4
    assert out["disclaimer"] == DISCLAIMER


def test_levels_invalid_symbol_returns_error():
    with patch.object(levels_tool, "symbol_exists", return_value=False):
        out = levels_tool.get_support_resistance("???", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "???"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# helpers — bonus coverage for symbol normalization
# --------------------------------------------------------------------------- #

def test_normalize_symbol_handles_whitespace_and_case():
    from mcp_server.helpers import normalize_symbol
    assert normalize_symbol("  reliance  ") == "RELIANCE"
    assert normalize_symbol("INFY") == "INFY"
    assert normalize_symbol(None) == ""
    assert normalize_symbol("") == ""


# --------------------------------------------------------------------------- #
# get_demand_supply_zones (Week 4B)
# --------------------------------------------------------------------------- #

def test_zones_valid_splits_demand_and_supply():
    rows = [
        {"zone_type": "DEMAND", "pattern": "DBR", "price_low": D("95.0"),
         "price_high": D("96.5"), "strength": 3, "location": "WHOLESALE",
         "is_fresh": 1, "last_tested": None, "status": "ACTIVE",
         "created_at": _dt.datetime(2026, 4, 28)},
        {"zone_type": "DEMAND", "pattern": "RBR", "price_low": D("90.0"),
         "price_high": D("91.0"), "strength": 2, "location": "RETAIL",
         "is_fresh": 0, "last_tested": _dt.datetime(2026, 4, 29), "status": "ACTIVE",
         "created_at": _dt.datetime(2026, 4, 27)},
        {"zone_type": "SUPPLY", "pattern": "DBD", "price_low": D("110.0"),
         "price_high": D("112.0"), "strength": 4, "location": "WHOLESALE",
         "is_fresh": 1, "last_tested": None, "status": "ACTIVE",
         "created_at": _dt.datetime(2026, 4, 28)},
    ]
    with patch.object(zones_tool, "symbol_exists", return_value=True), \
         patch.object(zones_tool, "fetch_all", return_value=rows):
        out = zones_tool.get_demand_supply_zones("infy", "daily", "ACTIVE")

    assert out["symbol"] == "INFY"
    assert out["timeframe"] == "daily"
    assert out["status_filter"] == "ACTIVE"
    assert out["count"] == 3
    assert len(out["demand_zones"]) == 2
    assert len(out["supply_zones"]) == 1
    assert out["supply_zones"][0]["pattern"] == "DBD"
    assert out["demand_zones"][0]["price_low"] == pytest.approx(95.0)
    assert out["disclaimer"] == DISCLAIMER


def test_zones_invalid_symbol_returns_error():
    with patch.object(zones_tool, "symbol_exists", return_value=False):
        out = zones_tool.get_demand_supply_zones("nope", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "nope"
    assert out["disclaimer"] == DISCLAIMER


def test_zones_empty_returns_data_and_message():
    with patch.object(zones_tool, "symbol_exists", return_value=True), \
         patch.object(zones_tool, "fetch_all", return_value=[]):
        out = zones_tool.get_demand_supply_zones("INFY", "daily")
    assert out["data"] == []
    assert "No demand/supply zones" in out["message"]
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_candlestick_patterns
# --------------------------------------------------------------------------- #

def test_candle_patterns_valid_returns_recent_first():
    rows = [
        {"candle_time": _dt.datetime(2026, 4, 30), "pattern_name": "HAMMER",
         "direction": "BULLISH", "strength": 80, "at_zone": 1, "volume_backed": 1},
        {"candle_time": _dt.datetime(2026, 4, 28), "pattern_name": "DOJI",
         "direction": "NEUTRAL", "strength": 40, "at_zone": 0, "volume_backed": 0},
    ]
    with patch.object(patterns_tool, "symbol_exists", return_value=True), \
         patch.object(patterns_tool, "fetch_all", return_value=rows):
        out = patterns_tool.get_candlestick_patterns("hdfcbank", "daily", 5)

    assert out["symbol"] == "HDFCBANK"
    assert out["count"] == 2
    assert out["patterns"][0]["pattern_name"] == "HAMMER"
    assert out["patterns"][0]["at_zone"] is True
    assert out["patterns"][1]["volume_backed"] is False
    assert out["disclaimer"] == DISCLAIMER


def test_candle_patterns_invalid_symbol_returns_error():
    with patch.object(patterns_tool, "symbol_exists", return_value=False):
        out = patterns_tool.get_candlestick_patterns("zzz", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "zzz"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_chart_patterns
# --------------------------------------------------------------------------- #

def test_chart_patterns_active_uses_pending_or_confirmed_filter():
    """Verify that the 'ACTIVE' default expands to status IN (PENDING,CONFIRMED)
    rather than a literal status='ACTIVE' that would never match the schema enum."""
    rows = [
        {"pattern_name": "DOUBLE_BOTTOM", "direction": "BULLISH",
         "start_time": _dt.datetime(2026, 4, 1), "end_time": _dt.datetime(2026, 4, 25),
         "target": D("120.0"), "status": "CONFIRMED", "confidence": 75},
    ]
    captured: dict = {}

    def fetch_all_mock(sql, params=None):
        captured["sql"] = " ".join(sql.split())
        captured["params"] = params
        return rows

    with patch.object(patterns_tool, "symbol_exists", return_value=True), \
         patch.object(patterns_tool, "fetch_all", side_effect=fetch_all_mock):
        out = patterns_tool.get_chart_patterns("INFY", "daily")  # default ACTIVE

    assert "PENDING" in captured["sql"] and "CONFIRMED" in captured["sql"]
    assert out["count"] == 1
    assert out["patterns"][0]["target"] == pytest.approx(120.0)
    assert out["status_filter"] == "ACTIVE"
    assert out["disclaimer"] == DISCLAIMER


def test_chart_patterns_invalid_symbol_returns_error():
    with patch.object(patterns_tool, "symbol_exists", return_value=False):
        out = patterns_tool.get_chart_patterns("nope", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "nope"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_fibonacci_levels
# --------------------------------------------------------------------------- #

def test_fibonacci_valid_returns_levels_map():
    rows = [
        {"direction": "UP", "swing_high": D("150.0"), "swing_low": D("100.0"),
         "swing_high_time": _dt.datetime(2026, 4, 25),
         "swing_low_time":  _dt.datetime(2026, 4, 10),
         "level_236": D("138.2"), "level_382": D("130.9"),
         "level_500": D("125.0"), "level_618": D("119.1"), "level_786": D("110.7"),
         "calculated_at": _dt.datetime(2026, 4, 30)},
        {"direction": "DOWN", "swing_high": D("160.0"), "swing_low": D("120.0"),
         "swing_high_time": _dt.datetime(2026, 4, 5),
         "swing_low_time":  _dt.datetime(2026, 4, 20),
         "level_236": D("129.4"), "level_382": D("135.3"),
         "level_500": D("140.0"), "level_618": D("144.7"), "level_786": D("151.4"),
         "calculated_at": _dt.datetime(2026, 4, 29)},
    ]
    with patch.object(fibonacci_tool, "symbol_exists", return_value=True), \
         patch.object(fibonacci_tool, "fetch_all", return_value=rows):
        out = fibonacci_tool.get_fibonacci_levels("RELIANCE", "daily")

    assert out["count"] == 2
    up = out["swings"][0]
    assert up["direction"] == "UP"
    assert up["swing_high"] == pytest.approx(150.0)
    assert up["levels"]["500"] == pytest.approx(125.0)
    assert set(up["levels"].keys()) == {"236", "382", "500", "618", "786"}
    assert out["disclaimer"] == DISCLAIMER


def test_fibonacci_invalid_symbol_returns_error():
    with patch.object(fibonacci_tool, "symbol_exists", return_value=False):
        out = fibonacci_tool.get_fibonacci_levels("???", "daily")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "???"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_volume_analysis (Week 4C)
# --------------------------------------------------------------------------- #

def test_volume_analysis_valid_composes_three_sources():
    vp = [
        {"time_slot": _dt.time(9, 15),  "avg_volume": 5_000_000, "percentile_rank": D("99.5")},
        {"time_slot": _dt.time(15, 25), "avg_volume": 4_200_000, "percentile_rank": D("95.0")},
        {"time_slot": _dt.time(11, 30), "avg_volume": 1_500_000, "percentile_rank": D("70.0")},
    ]
    # 21 OBV rows: latest=1100, 20-back=1000 → +10%
    obv = [
        {"candle_time": _dt.datetime(2026, 4, 30) - _dt.timedelta(days=i),
         "obv": 1100 - i * 5}
        for i in range(21)
    ]
    daily = [
        {"candle_date": _dt.date(2026, 4, 30) - _dt.timedelta(days=i),
         "volume": 2_000_000 if i == 0 else 1_000_000}
        for i in range(21)
    ]

    def fetch_all_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM volume_profile" in s:
            return vp
        if "FROM indicators" in s and "obv IS NOT NULL" in s:
            return obv
        if "FROM candles_daily" in s:
            return daily
        return []

    with patch.object(volume_tool, "symbol_exists", return_value=True), \
         patch.object(volume_tool, "fetch_all", side_effect=fetch_all_mock):
        out = volume_tool.get_volume_analysis("reliance")

    assert out["symbol"] == "RELIANCE"
    assert len(out["volume_hotspots"]) == 3
    assert out["peak_slot"]["time_slot"] == "09:15:00"
    assert out["peak_slot"]["avg_volume"] == 5_000_000
    assert out["obv_latest"]["value"] == 1100
    assert out["obv_latest"]["change_20d_pct"] == pytest.approx(10.0, rel=1e-3)
    # today_volume_ratio = 2_000_000 / 1_000_000 = 2.0
    assert out["today_volume_ratio"] == pytest.approx(2.0)
    assert out["disclaimer"] == DISCLAIMER


def test_volume_analysis_invalid_symbol_returns_error():
    with patch.object(volume_tool, "symbol_exists", return_value=False):
        out = volume_tool.get_volume_analysis("nope")
    assert out["error"] == "Symbol not found"
    assert out["symbol"] == "nope"
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# get_market_overview (Week 4C)
# --------------------------------------------------------------------------- #

def test_market_overview_returns_expected_structure():
    quotes = [
        {"symbol": "AAA", "last_price": D("105.0"), "last_time": _dt.datetime(2026, 4, 30, 15, 25), "day_volume": 1_000_000},
        {"symbol": "BBB", "last_price": D("95.0"),  "last_time": _dt.datetime(2026, 4, 30, 15, 25), "day_volume": 5_000_000},
        {"symbol": "CCC", "last_price": D("100.0"), "last_time": _dt.datetime(2026, 4, 30, 15, 25), "day_volume": 200_000},
    ]
    daily = [
        {"symbol": "AAA", "candle_date": _dt.date(2026, 4, 30), "close": D("105.0")},
        {"symbol": "AAA", "candle_date": _dt.date(2026, 4, 29), "close": D("100.0")},
        {"symbol": "BBB", "candle_date": _dt.date(2026, 4, 29), "close": D("100.0")},
        {"symbol": "CCC", "candle_date": _dt.date(2026, 4, 29), "close": D("100.0")},
    ]

    def fetch_all_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM stock_universe" in s and "WHERE symbol IN" in s:
            return []  # no index symbols in test universe
        if "candles_5min" in s:
            return quotes
        if "candles_daily" in s:
            return daily
        return []

    with patch.object(market_tool, "fetch_all", side_effect=fetch_all_mock):
        out = market_tool.get_market_overview()

    for key in ("indices", "top_gainers", "top_losers", "most_active", "breadth", "disclaimer"):
        assert key in out
    # AAA +5%, BBB -5%, CCC 0% → breadth: 1 advance, 1 decline, 1 unchanged
    assert out["breadth"] == {"advances": 1, "declines": 1, "unchanged": 1}
    assert out["top_gainers"][0]["symbol"] == "AAA"
    assert out["top_losers"][0]["symbol"] == "BBB"
    assert out["most_active"][0]["symbol"] == "BBB"
    assert out["indices"] == []
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# compare_stocks (Week 4C)
# --------------------------------------------------------------------------- #

def _comparison_fetchers(known_syms: set[str]):
    """Build (fetch_one_mock, fetch_all_mock) that respond for every symbol
    in ``known_syms`` with deterministic data."""
    def fetch_one_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_5min" in s:
            return {"candle_time": _dt.datetime(2026, 4, 30, 15, 25), "close": D("110.0")}
        if "FROM indicators" in s:
            return {"candle_time": _dt.datetime(2026, 4, 30),
                    "rsi_14": D("55.0"), "macd": D("1.0"), "macd_signal": D("0.5"),
                    "macd_hist": D("0.5"), "adx_14": D("28.0")}
        if "FROM trend_structure" in s:
            return {"structure": "UPTREND", "last_swing_type": "HH",
                    "last_swing_price": D("112.0"), "last_swing_time": _dt.datetime(2026, 4, 25)}
        if "FROM candle_patterns" in s:
            return {"candle_time": _dt.datetime(2026, 4, 29),
                    "pattern_name": "ENGULFING_BULL", "direction": "BULLISH", "strength": 80}
        return None

    def fetch_all_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_daily" in s:
            return [
                {"candle_date": _dt.date(2026, 4, 30) - _dt.timedelta(days=i),
                 "close": D("110.0") if i == 0 else D("100.0")}
                for i in range(32)
            ]
        return []
    return fetch_one_mock, fetch_all_mock


def test_compare_stocks_three_valid_symbols():
    one, all_ = _comparison_fetchers({"INFY", "TCS", "HDFCBANK"})
    with patch.object(compare_tool, "symbol_exists", return_value=True), \
         patch.object(compare_tool, "fetch_one", side_effect=one), \
         patch.object(compare_tool, "fetch_all", side_effect=all_):
        out = compare_tool.compare_stocks(["infy", "tcs", "hdfcbank"], "daily")

    assert out["count"] == 3
    assert [c["symbol"] for c in out["comparisons"]] == ["INFY", "TCS", "HDFCBANK"]
    first = out["comparisons"][0]
    assert first["change_pct"] == pytest.approx(10.0)
    assert first["indicators"]["rsi_14"] == pytest.approx(55.0)
    assert first["trend"]["structure"] == "UPTREND"
    assert first["latest_pattern"]["pattern_name"] == "ENGULFING_BULL"
    assert out["disclaimer"] == DISCLAIMER


def test_compare_stocks_mixed_valid_invalid():
    one, all_ = _comparison_fetchers({"INFY", "TCS"})

    def exists(sym):
        return sym in {"INFY", "TCS"}

    with patch.object(compare_tool, "symbol_exists", side_effect=exists), \
         patch.object(compare_tool, "fetch_one", side_effect=one), \
         patch.object(compare_tool, "fetch_all", side_effect=all_):
        out = compare_tool.compare_stocks(["INFY", "BOGUS_X", "TCS"], "daily")

    assert out["count"] == 3
    err_entry = next(c for c in out["comparisons"] if "error" in c)
    assert err_entry["symbol"] == "BOGUS_X"
    assert err_entry["error"] == "Symbol not found"
    valid_entries = [c for c in out["comparisons"] if "error" not in c]
    assert len(valid_entries) == 2
    assert {c["symbol"] for c in valid_entries} == {"INFY", "TCS"}


def test_compare_stocks_single_symbol_returns_error():
    out = compare_tool.compare_stocks(["INFY"], "daily")
    assert out["error"].startswith("compare_stocks requires at least 2")
    assert out["disclaimer"] == DISCLAIMER


def test_compare_stocks_too_many_symbols_returns_error():
    out = compare_tool.compare_stocks(["A", "B", "C", "D", "E", "F"], "daily")
    assert out["error"].endswith("at most 5 symbols")
    assert out["count"] == 6
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# screen_stocks (Week 4C)
# --------------------------------------------------------------------------- #

def test_screen_stocks_no_filters_returns_error():
    out = screener_tool.screen_stocks({})
    assert out["error"].startswith("At least one filter")
    assert out["disclaimer"] == DISCLAIMER

    out2 = screener_tool.screen_stocks(None)
    assert out2["error"].startswith("At least one filter")


def test_screen_stocks_rsi_filter_builds_correct_sql():
    captured: dict = {}

    def fetch_all_mock(sql, params=None):
        captured["sql"] = " ".join(sql.split())
        captured["params"] = params
        return [
            {"symbol": "INFY", "sector": "IT",
             "rsi_14": D("65.0"), "adx_14": D("30.0"), "macd_signal": D("0.5")},
        ]

    with patch.object(screener_tool, "fetch_all", side_effect=fetch_all_mock):
        out = screener_tool.screen_stocks({"rsi_min": 60, "rsi_max": 70})

    assert "ind.rsi_14 >= %s" in captured["sql"]
    assert "ind.rsi_14 <= %s" in captured["sql"]
    # No trend/zone/pattern/volume joins should appear when those filters are off.
    assert "trend_structure" not in captured["sql"]
    assert "demand_supply_zones" not in captured["sql"]
    assert "candle_patterns" not in captured["sql"]
    # rsi_min, rsi_max, then LIMIT
    assert captured["params"][:2] == (60.0, 70.0)
    assert captured["params"][-1] == screener_tool.MAX_RESULTS

    assert out["count"] == 1
    assert out["matches"][0]["symbol"] == "INFY"
    assert "rsi>=60" in out["matches"][0]["matched"]
    assert out["disclaimer"] == DISCLAIMER


def test_screen_stocks_multi_filter_combines_clauses():
    captured: dict = {}

    def fetch_all_mock(sql, params=None):
        captured["sql"] = " ".join(sql.split())
        captured["params"] = params
        return [
            {"symbol": "TCS", "sector": "IT",
             "rsi_14": D("62.0"), "adx_14": D("32.0"), "macd_signal": D("0.7"),
             "trend_structure": "UPTREND", "vol_ratio": D("1.8")},
        ]

    with patch.object(screener_tool, "fetch_all", side_effect=fetch_all_mock):
        out = screener_tool.screen_stocks({
            "rsi_min": 50,
            "adx_min": 25,
            "trend": "uptrend",
            "min_volume_ratio": 1.5,
            "sector": "IT",
        })

    sql = captured["sql"]
    assert "ind.rsi_14 >= %s" in sql
    assert "ind.adx_14 >= %s" in sql
    assert "ts.structure = %s" in sql
    assert "u.sector = %s" in sql
    assert "today_vol" in sql and "avg20_vol" in sql

    match = out["matches"][0]
    assert match["trend"] == "UPTREND"
    assert match["vol_ratio"] == pytest.approx(1.8)
    reasons = match["matched"]
    assert "rsi>=50" in reasons
    assert "adx>=25" in reasons
    assert "trend=UPTREND" in reasons
    assert "sector=IT" in reasons
    assert "vol_ratio>=1.5" in reasons


def test_screen_stocks_invalid_trend_returns_error():
    out = screener_tool.screen_stocks({"trend": "WHATEVER"})
    assert "trend must be one of" in out["error"]
    assert out["disclaimer"] == DISCLAIMER


# --------------------------------------------------------------------------- #
# Fallback to daily candles when intraday data is missing or stale
# --------------------------------------------------------------------------- #

_DAILY_TWO = [
    {"candle_date": _dt.date(2026, 11, 23), "high": D("1390.0"), "low": D("1346.9"),
     "close": D("1351.0"), "volume": 15_392_522},
    {"candle_date": _dt.date(2026, 11, 20), "high": D("1383.0"), "low": D("1356.1"),
     "close": D("1377.5"), "volume": 13_167_730},
]


def _quote_mocks(last_5min):
    def fetch_one_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_5min" in s and "LIMIT 1" in s:
            return last_5min
        if "MAX(high)" in s:
            raise AssertionError("intraday aggregate must not run on daily fallback")
        return None

    def fetch_all_mock(sql, params=None):
        s = " ".join(sql.split())
        if "FROM candles_daily" in s:
            return _DAILY_TWO
        return []
    return fetch_one_mock, fetch_all_mock


@pytest.mark.parametrize("last_5min", [
    None,  # 5min table empty for this symbol
    {"candle_time": _dt.datetime(2026, 10, 16, 15, 25), "open": D("1209.5"),
     "high": D("1211.2"), "low": D("1209.5"), "close": D("1211.2"), "volume": 449},
])
def test_quote_falls_back_to_daily_when_intraday_missing_or_stale(last_5min):
    one, all_ = _quote_mocks(last_5min)
    with patch.object(quote_tool, "symbol_exists", return_value=True), \
         patch.object(quote_tool, "fetch_one", side_effect=one), \
         patch.object(quote_tool, "fetch_all", side_effect=all_):
        out = quote_tool.get_stock_quote("RELIANCE")

    assert "error" not in out
    assert out["source"] == "daily"
    assert out["last_price"] == pytest.approx(1351.0)
    assert out["prev_close"] == pytest.approx(1377.5)
    assert out["change_pct"] == pytest.approx((1351.0 - 1377.5) / 1377.5 * 100, rel=1e-4)
    assert out["day_high"] == pytest.approx(1390.0)
    assert out["volume"] == 15_392_522
    assert out["as_of"] == "2026-11-23"


def test_quote_no_intraday_and_no_daily_returns_error():
    def none_one(sql, params=None):
        return None

    with patch.object(quote_tool, "symbol_exists", return_value=True), \
         patch.object(quote_tool, "fetch_one", side_effect=none_one), \
         patch.object(quote_tool, "fetch_all", return_value=[]):
        out = quote_tool.get_stock_quote("RELIANCE")
    assert out["error"] == "No data available"


def test_compare_stocks_falls_back_to_daily_when_5min_empty():
    one, all_ = _comparison_fetchers({"INFY", "TCS"})

    def one_no_5min(sql, params=None):
        if "FROM candles_5min" in " ".join(sql.split()):
            return None
        return one(sql, params)

    with patch.object(compare_tool, "symbol_exists", return_value=True), \
         patch.object(compare_tool, "fetch_one", side_effect=one_no_5min), \
         patch.object(compare_tool, "fetch_all", side_effect=all_):
        out = compare_tool.compare_stocks(["INFY", "TCS"], "daily")

    first = out["comparisons"][0]
    # Daily mock: newest close 110, every older close 100.
    assert first["price_source"] == "daily"
    assert first["last_price"] == pytest.approx(110.0)
    assert first["prev_close"] == pytest.approx(100.0)
    assert first["change_pct"] == pytest.approx(10.0)
    assert first["return_30d_pct"] == pytest.approx(10.0)


def test_compare_stocks_falls_back_to_daily_when_5min_stale():
    one, all_ = _comparison_fetchers({"INFY", "TCS"})

    def one_stale_5min(sql, params=None):
        if "FROM candles_5min" in " ".join(sql.split()):
            return {"candle_time": _dt.datetime(2026, 4, 1, 15, 25), "close": D("90.0")}
        return one(sql, params)

    with patch.object(compare_tool, "symbol_exists", return_value=True), \
         patch.object(compare_tool, "fetch_one", side_effect=one_stale_5min), \
         patch.object(compare_tool, "fetch_all", side_effect=all_):
        out = compare_tool.compare_stocks(["INFY", "TCS"], "daily")

    first = out["comparisons"][0]
    assert first["price_source"] == "daily"
    assert first["last_price"] == pytest.approx(110.0)
    assert first["change_pct"] == pytest.approx(10.0)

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
from mcp_server.tools import fibonacci as fibonacci_tool
from mcp_server.tools import indicators as indicators_tool
from mcp_server.tools import levels as levels_tool
from mcp_server.tools import ohlc as ohlc_tool
from mcp_server.tools import patterns as patterns_tool
from mcp_server.tools import quote as quote_tool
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

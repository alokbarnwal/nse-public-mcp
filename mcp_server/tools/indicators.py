"""get_technical_indicators — latest computed indicator row for a (symbol, timeframe).

Pulls the most recent row from the ``indicators`` table populated by
``indicators/runner.py``. All 10 indicator families are returned in a single
``indicators`` map; ``vwap`` is NULL for daily timeframe by design.
"""

from __future__ import annotations

from db.connection import fetch_one
from mcp_server.helpers import (
    DISCLAIMER,
    VALID_TIMEFRAMES,
    error_response,
    invalid_timeframe_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)

_INDICATOR_COLUMNS = (
    "ema_9", "ema_21", "ema_50", "ema_200",
    "sma_50", "sma_200",
    "rsi_14",
    "macd", "macd_signal", "macd_hist",
    "bb_upper", "bb_middle", "bb_lower",
    "adx_14", "di_plus", "di_minus",
    "stoch_k", "stoch_d",
    "atr_14",
    "obv",
    "vwap",
)


def get_technical_indicators(symbol: str, timeframe: str = "daily") -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    cols = ", ".join(_INDICATOR_COLUMNS)
    row = fetch_one(
        f"""SELECT candle_time, {cols}
              FROM indicators
             WHERE symbol = %s AND timeframe = %s
             ORDER BY candle_time DESC
             LIMIT 1""",
        (sym, timeframe),
    )
    if row is None:
        return {
            "error": "No indicator data available",
            "symbol": sym,
            "timeframe": timeframe,
            "disclaimer": DISCLAIMER,
        }

    return {
        "symbol": sym,
        "timeframe": timeframe,
        "as_of": to_jsonable(row["candle_time"]),
        "indicators": {col: to_jsonable(row[col]) for col in _INDICATOR_COLUMNS},
        "disclaimer": DISCLAIMER,
    }

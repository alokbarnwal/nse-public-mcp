"""get_ohlc_data — recent OHLCV candles for a (symbol, timeframe).

Resolves the timeframe to its candles_<tf> table via TIMEFRAME_TABLE so we
share exactly the same naming as the rest of the codebase.
"""

from __future__ import annotations

from data.updater import TIMEFRAME_TABLE, TIMEFRAME_TIME_COLUMN
from db.connection import fetch_all
from mcp_server.helpers import (
    DISCLAIMER,
    VALID_TIMEFRAMES,
    error_response,
    invalid_timeframe_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)

DEFAULT_LIMIT = 50
MAX_LIMIT = 500


def get_ohlc_data(symbol: str, timeframe: str = "daily", limit: int = DEFAULT_LIMIT) -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    try:
        limit_i = int(limit)
    except (TypeError, ValueError):
        limit_i = DEFAULT_LIMIT
    limit_i = max(1, min(limit_i, MAX_LIMIT))

    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]

    rows = fetch_all(
        f"""SELECT `{time_col}` AS t, open, high, low, close, volume
              FROM `{table}`
             WHERE symbol = %s
             ORDER BY `{time_col}` DESC
             LIMIT %s""",
        (sym, limit_i),
    )

    candles = [
        {
            "time": to_jsonable(r["t"]),
            "open": to_jsonable(r["open"]),
            "high": to_jsonable(r["high"]),
            "low": to_jsonable(r["low"]),
            "close": to_jsonable(r["close"]),
            "volume": int(r["volume"] or 0),
        }
        for r in rows
    ]

    return {
        "symbol": sym,
        "timeframe": timeframe,
        "count": len(candles),
        "candles": candles,
        "disclaimer": DISCLAIMER,
    }

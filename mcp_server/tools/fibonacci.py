"""get_fibonacci_levels — latest swing(s) per (symbol, timeframe).

The fibonacci_levels schema has UNIQUE (symbol, timeframe, direction), so
at most one UP swing and one DOWN swing exist per pair. Both are returned
when present, sorted by ``calculated_at`` desc.
"""

from __future__ import annotations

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


def get_fibonacci_levels(symbol: str, timeframe: str = "daily") -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    rows = fetch_all(
        """SELECT direction, swing_high, swing_low,
                  swing_high_time, swing_low_time,
                  level_236, level_382, level_500, level_618, level_786,
                  calculated_at
             FROM fibonacci_levels
            WHERE symbol = %s AND timeframe = %s
            ORDER BY calculated_at DESC""",
        (sym, timeframe),
    )

    if not rows:
        return {
            "symbol": sym,
            "timeframe": timeframe,
            "data": [],
            "message": f"No fibonacci levels found for {sym}",
            "disclaimer": DISCLAIMER,
        }

    swings = [
        {
            "direction": r["direction"],
            "swing_high": to_jsonable(r["swing_high"]),
            "swing_low": to_jsonable(r["swing_low"]),
            "swing_high_time": to_jsonable(r["swing_high_time"]),
            "swing_low_time": to_jsonable(r["swing_low_time"]),
            "levels": {
                "236": to_jsonable(r["level_236"]),
                "382": to_jsonable(r["level_382"]),
                "500": to_jsonable(r["level_500"]),
                "618": to_jsonable(r["level_618"]),
                "786": to_jsonable(r["level_786"]),
            },
            "calculated_at": to_jsonable(r["calculated_at"]),
        }
        for r in rows
    ]
    return {
        "symbol": sym,
        "timeframe": timeframe,
        "count": len(swings),
        "swings": swings,
        "disclaimer": DISCLAIMER,
    }

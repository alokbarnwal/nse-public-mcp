"""get_support_resistance — pivot points + historical S/R for a (symbol, timeframe).

Splits ``support_resistance`` rows into two buckets keyed by ``level_type``
prefix: PIVOT_* (intraday/floor pivots) vs HISTORICAL_* (touch-counted highs/lows).
Levels are returned in descending price order for easy chart overlay.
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


def get_support_resistance(symbol: str, timeframe: str = "daily") -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    rows = fetch_all(
        """SELECT level_type, price, strength, last_tested, status, created_at
             FROM support_resistance
            WHERE symbol = %s AND timeframe = %s
            ORDER BY price DESC""",
        (sym, timeframe),
    )

    pivots: list[dict] = []
    historical: list[dict] = []
    for r in rows:
        item = {
            "level_type": r["level_type"],
            "price": to_jsonable(r["price"]),
            "strength": int(r["strength"]) if r["strength"] is not None else 0,
            "last_tested": to_jsonable(r["last_tested"]),
            "status": r["status"],
        }
        lt = (r["level_type"] or "")
        if lt.startswith("PIVOT_"):
            pivots.append(item)
        else:
            historical.append(item)

    return {
        "symbol": sym,
        "timeframe": timeframe,
        "pivots": pivots,
        "historical": historical,
        "count": len(rows),
        "disclaimer": DISCLAIMER,
    }

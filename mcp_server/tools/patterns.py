"""Pattern tools — single-bar candlestick patterns and multi-bar chart patterns.

Both share the same module since their schemas differ only slightly and the
mental model is identical: append-style event tables read newest-first.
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

DEFAULT_LIMIT = 20
MAX_LIMIT = 200


def get_candlestick_patterns(symbol: str, timeframe: str = "daily", limit: int = DEFAULT_LIMIT) -> dict:
    """Recent single-bar candlestick patterns from the candle_patterns table."""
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

    rows = fetch_all(
        """SELECT candle_time, pattern_name, direction, strength,
                  at_zone, volume_backed
             FROM candle_patterns
            WHERE symbol = %s AND timeframe = %s
            ORDER BY candle_time DESC
            LIMIT %s""",
        (sym, timeframe, limit_i),
    )

    if not rows:
        return {
            "symbol": sym,
            "timeframe": timeframe,
            "data": [],
            "message": f"No candlestick patterns found for {sym}",
            "disclaimer": DISCLAIMER,
        }

    patterns = [
        {
            "candle_time": to_jsonable(r["candle_time"]),
            "pattern_name": r["pattern_name"],
            "direction": r["direction"],
            "strength": int(r["strength"]) if r["strength"] is not None else None,
            "at_zone": bool(r["at_zone"]) if r["at_zone"] is not None else False,
            "volume_backed": bool(r["volume_backed"]) if r["volume_backed"] is not None else False,
        }
        for r in rows
    ]
    return {
        "symbol": sym,
        "timeframe": timeframe,
        "count": len(patterns),
        "patterns": patterns,
        "disclaimer": DISCLAIMER,
    }


def get_chart_patterns(symbol: str, timeframe: str = "daily", status: str = "ACTIVE") -> dict:
    """Multi-bar geometric chart patterns from the chart_patterns table.

    The schema's status enum is PENDING / CONFIRMED / INVALIDATED. We treat
    the convenience value 'ACTIVE' (the spec default) as "not invalidated yet"
    i.e. status IN ('PENDING','CONFIRMED'). 'ALL' skips the filter entirely;
    any other value is matched literally so callers can request, say,
    'INVALIDATED' for post-mortem analysis.
    """
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response(sym, timeframe)

    status_norm = (status or "").strip().upper() or "ACTIVE"

    base_sql = """SELECT pattern_name, direction, start_time, end_time,
                         target, status, confidence
                    FROM chart_patterns
                   WHERE symbol = %s AND timeframe = %s"""

    if status_norm == "ALL":
        rows = fetch_all(base_sql + " ORDER BY end_time DESC", (sym, timeframe))
    elif status_norm == "ACTIVE":
        rows = fetch_all(
            base_sql + " AND status IN ('PENDING','CONFIRMED') ORDER BY end_time DESC",
            (sym, timeframe),
        )
    else:
        rows = fetch_all(
            base_sql + " AND status = %s ORDER BY end_time DESC",
            (sym, timeframe, status_norm),
        )

    if not rows:
        return {
            "symbol": sym,
            "timeframe": timeframe,
            "status_filter": status_norm,
            "data": [],
            "message": f"No chart patterns found for {sym}",
            "disclaimer": DISCLAIMER,
        }

    patterns = [
        {
            "pattern_name": r["pattern_name"],
            "direction": r["direction"],
            "start_time": to_jsonable(r["start_time"]),
            "end_time": to_jsonable(r["end_time"]),
            "target": to_jsonable(r["target"]),
            "status": r["status"],
            "confidence": int(r["confidence"]) if r["confidence"] is not None else None,
        }
        for r in rows
    ]
    return {
        "symbol": sym,
        "timeframe": timeframe,
        "status_filter": status_norm,
        "count": len(patterns),
        "patterns": patterns,
        "disclaimer": DISCLAIMER,
    }

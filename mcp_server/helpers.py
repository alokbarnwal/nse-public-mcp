"""Shared helpers for MCP tools — symbol normalization, response formatting,
and DECIMAL/datetime → JSON coercion. No FastMCP dependency here so the tool
modules stay testable without the server runtime installed.
"""

from __future__ import annotations

import datetime as _dt
import decimal
from typing import Any

from db.connection import fetch_one

DISCLAIMER = "Educational only. Not investment advice."

VALID_TIMEFRAMES = ("daily", "15min", "5min")


def normalize_symbol(symbol: Any) -> str:
    """Uppercase + strip. Returns '' for None / non-string input so downstream
    callers can treat empty as 'invalid'."""
    if symbol is None:
        return ""
    try:
        return str(symbol).strip().upper()
    except Exception:
        return ""


def symbol_exists(symbol: str) -> bool:
    """True iff ``symbol`` is in stock_universe. Cheap existence probe used by
    every tool to short-circuit on bad input before issuing the real query."""
    if not symbol:
        return False
    row = fetch_one(
        "SELECT 1 AS hit FROM stock_universe WHERE symbol = %s LIMIT 1",
        (symbol,),
    )
    return row is not None


def error_response(symbol_input: Any, message: str = "Symbol not found") -> dict:
    """Standard error envelope. Always carries the disclaimer."""
    return {
        "error": message,
        "symbol": symbol_input,
        "disclaimer": DISCLAIMER,
    }


def invalid_timeframe_response(symbol: str, timeframe: Any) -> dict:
    return {
        "error": "Invalid timeframe",
        "symbol": symbol,
        "timeframe": timeframe,
        "valid_timeframes": list(VALID_TIMEFRAMES),
        "disclaimer": DISCLAIMER,
    }


def to_jsonable(value: Any) -> Any:
    """Coerce DB-native values (DECIMAL, datetime, date) into JSON-friendly
    primitives. Floats and ints pass through; everything else is left as-is."""
    if value is None:
        return None
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, _dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, _dt.date):
        return value.isoformat()
    return value


def jsonify_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: to_jsonable(v) for k, v in row.items()}

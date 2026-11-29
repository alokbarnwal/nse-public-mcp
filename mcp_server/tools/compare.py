"""compare_stocks — side-by-side snapshot of 2-5 symbols.

Per-symbol fan-out (max 5 × ~5 small queries) is fine here; bulk JOINs
would obscure the per-symbol error envelope the spec requires.
"""

from __future__ import annotations

from typing import Any

from db.connection import fetch_all, fetch_one
from mcp_server.helpers import (
    DISCLAIMER,
    VALID_TIMEFRAMES,
    invalid_timeframe_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)

MIN_SYMBOLS = 2
MAX_SYMBOLS = 5


def _fetch_one_comparison(sym: str, timeframe: str) -> dict:
    latest_5min = fetch_one(
        """SELECT candle_time, close
             FROM candles_5min
            WHERE symbol = %s
            ORDER BY candle_time DESC
            LIMIT 1""",
        (sym,),
    )
    daily = fetch_all(
        """SELECT candle_date, close
             FROM candles_daily
            WHERE symbol = %s
            ORDER BY candle_date DESC
            LIMIT 32""",
        (sym,),
    )
    ind = fetch_one(
        """SELECT candle_time, rsi_14, macd, macd_signal, macd_hist, adx_14
             FROM indicators
            WHERE symbol = %s AND timeframe = %s
            ORDER BY candle_time DESC
            LIMIT 1""",
        (sym, timeframe),
    )
    trend = fetch_one(
        """SELECT structure, last_swing_type, last_swing_price, last_swing_time
             FROM trend_structure
            WHERE symbol = %s AND timeframe = %s
            LIMIT 1""",
        (sym, timeframe),
    )
    pat = fetch_one(
        """SELECT candle_time, pattern_name, direction, strength
             FROM candle_patterns
            WHERE symbol = %s AND timeframe = %s
            ORDER BY candle_time DESC
            LIMIT 1""",
        (sym, timeframe),
    )

    last_price = float(latest_5min["close"]) if latest_5min and latest_5min["close"] is not None else None
    last_time = latest_5min["candle_time"] if latest_5min else None
    last_date = last_time.date() if last_time and hasattr(last_time, "date") else None

    # Fall back to the newest daily candle when the 5min table has no row for
    # this symbol, or its newest bar is older than the newest daily candle.
    # Without this, last_price, change_pct and return_30d_pct all come back
    # null while prev_close silently holds the latest close.
    price_source = "5min"
    if daily and (last_price is None
                  or last_date is None
                  or last_date < daily[0]["candle_date"]):
        last_price = float(daily[0]["close"])
        last_date = daily[0]["candle_date"]
        price_source = "daily"
    elif last_price is None:
        price_source = None

    prev_close: float | None = None
    if daily:
        if last_date and daily[0]["candle_date"] == last_date and len(daily) >= 2:
            prev_close = float(daily[1]["close"])
        elif last_date and daily[0]["candle_date"] == last_date:
            prev_close = None
        else:
            prev_close = float(daily[0]["close"])

    change_pct: float | None = None
    if prev_close and last_price:
        change_pct = round(((last_price - prev_close) / prev_close) * 100.0, 4)

    # 30-day return: compare last_price to ~30 trading-day-old close
    return_30d_pct: float | None = None
    if daily and len(daily) > 30 and last_price is not None:
        old_close = float(daily[30]["close"])
        if old_close:
            return_30d_pct = round(((last_price - old_close) / old_close) * 100.0, 4)

    return {
        "symbol": sym,
        "last_price": last_price,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "return_30d_pct": return_30d_pct,
        "price_source": price_source,
        "indicators": {
            "rsi_14":      to_jsonable(ind["rsi_14"])      if ind else None,
            "macd":        to_jsonable(ind["macd"])        if ind else None,
            "macd_signal": to_jsonable(ind["macd_signal"]) if ind else None,
            "macd_hist":   to_jsonable(ind["macd_hist"])   if ind else None,
            "adx_14":      to_jsonable(ind["adx_14"])      if ind else None,
        },
        "trend": {
            "structure":       trend["structure"]       if trend else None,
            "last_swing_type": trend["last_swing_type"] if trend else None,
            "last_swing_price": to_jsonable(trend["last_swing_price"]) if trend else None,
        },
        "latest_pattern": (
            {
                "candle_time":  to_jsonable(pat["candle_time"]),
                "pattern_name": pat["pattern_name"],
                "direction":    pat["direction"],
                "strength":     int(pat["strength"]) if pat["strength"] is not None else None,
            }
            if pat else None
        ),
    }


def compare_stocks(symbols: Any, timeframe: str = "daily") -> dict:
    if not isinstance(symbols, (list, tuple)):
        return {
            "error": "symbols must be a list of 2-5 strings",
            "disclaimer": DISCLAIMER,
        }
    if len(symbols) < MIN_SYMBOLS:
        return {
            "error": f"compare_stocks requires at least {MIN_SYMBOLS} symbols",
            "count": len(symbols),
            "disclaimer": DISCLAIMER,
        }
    if len(symbols) > MAX_SYMBOLS:
        return {
            "error": f"compare_stocks supports at most {MAX_SYMBOLS} symbols",
            "count": len(symbols),
            "disclaimer": DISCLAIMER,
        }
    if timeframe not in VALID_TIMEFRAMES:
        return invalid_timeframe_response("(multi)", timeframe)

    comparisons: list[dict] = []
    for raw in symbols:
        sym = normalize_symbol(raw)
        if not sym or not symbol_exists(sym):
            comparisons.append({"symbol": raw, "error": "Symbol not found"})
            continue
        comparisons.append(_fetch_one_comparison(sym, timeframe))

    return {
        "timeframe": timeframe,
        "count": len(comparisons),
        "comparisons": comparisons,
        "disclaimer": DISCLAIMER,
    }

"""get_stock_quote — latest price snapshot for an NSE stock.

Composition: latest 5min candle (close + intraday-day aggregates from candles_5min)
plus the previous trading day's close from candles_daily for change %.
"""

from __future__ import annotations

from db.connection import fetch_all, fetch_one
from mcp_server.helpers import (
    DISCLAIMER,
    error_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)


def get_stock_quote(symbol: str) -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)

    last_5min = fetch_one(
        """SELECT candle_time, open, high, low, close, volume
             FROM candles_5min
            WHERE symbol = %s
            ORDER BY candle_time DESC
            LIMIT 1""",
        (sym,),
    )
    if last_5min is None:
        return {
            "error": "No data available",
            "symbol": sym,
            "disclaimer": DISCLAIMER,
        }

    last_price = to_jsonable(last_5min["close"])
    last_time = last_5min["candle_time"]

    # Previous close: most recent prior daily candle. Pull the latest two daily
    # rows; if there's a daily row dated the same as the 5min candle, treat
    # the older row as prev_close, otherwise the newest daily row is prev_close.
    daily_rows = fetch_all(
        """SELECT candle_date, close
             FROM candles_daily
            WHERE symbol = %s
            ORDER BY candle_date DESC
            LIMIT 2""",
        (sym,),
    )
    prev_close: float | None = None
    if daily_rows:
        same_day = last_time.date() if hasattr(last_time, "date") else None
        if same_day and daily_rows[0]["candle_date"] == same_day and len(daily_rows) >= 2:
            prev_close = to_jsonable(daily_rows[1]["close"])
        elif same_day and daily_rows[0]["candle_date"] == same_day:
            prev_close = None
        else:
            prev_close = to_jsonable(daily_rows[0]["close"])

    change: float | None = None
    change_pct: float | None = None
    if prev_close is not None and last_price is not None and prev_close != 0:
        change = float(last_price) - float(prev_close)
        change_pct = (change / float(prev_close)) * 100.0

    # Intraday aggregates: high/low/total volume across all 5min bars on the
    # same trading date as the latest candle.
    day_agg = fetch_one(
        """SELECT MAX(high) AS day_high,
                  MIN(low)  AS day_low,
                  SUM(volume) AS day_volume
             FROM candles_5min
            WHERE symbol = %s
              AND DATE(candle_time) = DATE(%s)""",
        (sym, last_time),
    ) or {}

    return {
        "symbol": sym,
        "last_price": last_price,
        "prev_close": prev_close,
        "change": round(change, 4) if change is not None else None,
        "change_pct": round(change_pct, 4) if change_pct is not None else None,
        "day_high": to_jsonable(day_agg.get("day_high")),
        "day_low": to_jsonable(day_agg.get("day_low")),
        "volume": int(day_agg["day_volume"]) if day_agg.get("day_volume") else 0,
        "as_of": to_jsonable(last_time),
        "disclaimer": DISCLAIMER,
    }

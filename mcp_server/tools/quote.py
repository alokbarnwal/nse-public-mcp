"""get_stock_quote — latest price snapshot for an NSE stock.

Composition: latest 5min candle (close + intraday-day aggregates from candles_5min)
plus the previous trading day's close from candles_daily for change %.

When the 5min table has no rows for the symbol, or its newest bar is older
than the newest daily candle, the quote falls back to the daily candles.
``source`` in the payload says which table the price came from.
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


def _as_date(value):
    """datetime → date; date passes through; anything else → None."""
    if value is None:
        return None
    if hasattr(value, "date") and callable(value.date):
        return value.date()
    return value


def _daily_quote(sym: str, daily_rows: list[dict]) -> dict:
    """Quote built from the two newest daily candles."""
    latest = daily_rows[0]
    last_price = to_jsonable(latest["close"])
    prev_close = to_jsonable(daily_rows[1]["close"]) if len(daily_rows) >= 2 else None

    change: float | None = None
    change_pct: float | None = None
    if prev_close is not None and last_price is not None and prev_close != 0:
        change = float(last_price) - float(prev_close)
        change_pct = (change / float(prev_close)) * 100.0

    volume = latest.get("volume")
    return {
        "symbol": sym,
        "last_price": last_price,
        "prev_close": prev_close,
        "change": round(change, 4) if change is not None else None,
        "change_pct": round(change_pct, 4) if change_pct is not None else None,
        "day_high": to_jsonable(latest.get("high")),
        "day_low": to_jsonable(latest.get("low")),
        "volume": int(volume) if volume else 0,
        "as_of": to_jsonable(latest["candle_date"]),
        "source": "daily",
        "disclaimer": DISCLAIMER,
    }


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

    daily_rows = fetch_all(
        """SELECT candle_date, high, low, close, volume
             FROM candles_daily
            WHERE symbol = %s
            ORDER BY candle_date DESC
            LIMIT 2""",
        (sym,),
    )

    intraday_date = _as_date(last_5min["candle_time"]) if last_5min else None
    latest_daily_date = daily_rows[0]["candle_date"] if daily_rows else None
    intraday_is_current = (
        last_5min is not None
        and last_5min.get("close") is not None
        and (latest_daily_date is None
             or (intraday_date is not None and intraday_date >= latest_daily_date))
    )

    if not intraday_is_current:
        if not daily_rows:
            return {
                "error": "No data available",
                "symbol": sym,
                "disclaimer": DISCLAIMER,
            }
        return _daily_quote(sym, daily_rows)

    last_price = to_jsonable(last_5min["close"])
    last_time = last_5min["candle_time"]

    # Previous close: most recent prior daily candle. If there's a daily row
    # dated the same as the 5min candle, the older row is prev_close,
    # otherwise the newest daily row is prev_close.
    prev_close: float | None = None
    if daily_rows:
        if daily_rows[0]["candle_date"] == intraday_date and len(daily_rows) >= 2:
            prev_close = to_jsonable(daily_rows[1]["close"])
        elif daily_rows[0]["candle_date"] == intraday_date:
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
        "source": "5min",
        "disclaimer": DISCLAIMER,
    }

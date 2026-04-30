"""get_volume_analysis — three-source volume diagnostic for a single symbol.

1. Top-5 intraday slots from volume_profile (5min resolution) + the peak slot
2. OBV trend: latest value + 20-period change %, both from the indicators table
3. today_volume_ratio: today's daily volume divided by the 20-day average
"""

from __future__ import annotations

from db.connection import fetch_all
from mcp_server.helpers import (
    DISCLAIMER,
    error_response,
    normalize_symbol,
    symbol_exists,
    to_jsonable,
)


def get_volume_analysis(symbol: str) -> dict:
    raw = symbol
    sym = normalize_symbol(symbol)
    if not sym or not symbol_exists(sym):
        return error_response(raw)

    # 1. Hotspots — top 5 5min slots by avg volume.
    vp_rows = fetch_all(
        """SELECT time_slot, avg_volume, percentile_rank
             FROM volume_profile
            WHERE symbol = %s AND timeframe = '5min'
            ORDER BY avg_volume DESC
            LIMIT 5""",
        (sym,),
    )
    hotspots = [
        {
            "time_slot": str(r["time_slot"]),
            "avg_volume": int(r["avg_volume"] or 0),
            "percentile_rank": to_jsonable(r["percentile_rank"]),
        }
        for r in vp_rows
    ]
    peak_slot = hotspots[0] if hotspots else None

    # 2. OBV — latest value + 20-period change %. Pull 21 rows so [0] = latest
    # and [20] = the row 20 periods earlier; if the series is shorter, fall
    # back to whichever row is at the tail.
    obv_rows = fetch_all(
        """SELECT candle_time, obv
             FROM indicators
            WHERE symbol = %s AND timeframe = 'daily' AND obv IS NOT NULL
            ORDER BY candle_time DESC
            LIMIT 21""",
        (sym,),
    )
    obv_latest: dict | None = None
    if obv_rows:
        latest = obv_rows[0]
        prior = obv_rows[20] if len(obv_rows) > 20 else obv_rows[-1]
        latest_v = int(latest["obv"]) if latest["obv"] is not None else None
        prior_v = int(prior["obv"]) if prior["obv"] is not None else None
        change_pct = None
        if latest_v is not None and prior_v not in (None, 0):
            change_pct = round(((latest_v - prior_v) / abs(prior_v)) * 100.0, 4)
        obv_latest = {
            "value": latest_v,
            "as_of": to_jsonable(latest["candle_time"]),
            "change_20d_pct": change_pct,
        }

    # 3. today_volume_ratio — today's daily volume vs 20-day average.
    daily_rows = fetch_all(
        """SELECT candle_date, volume
             FROM candles_daily
            WHERE symbol = %s
            ORDER BY candle_date DESC
            LIMIT 21""",
        (sym,),
    )
    today_volume_ratio: float | None = None
    today_volume: int | None = None
    if daily_rows:
        today_volume = int(daily_rows[0]["volume"] or 0)
        prior20 = [int(r["volume"]) for r in daily_rows[1:21] if r["volume"]]
        if prior20:
            avg20 = sum(prior20) / len(prior20)
            if avg20 > 0:
                today_volume_ratio = round(today_volume / avg20, 4)

    return {
        "symbol": sym,
        "volume_hotspots": hotspots,
        "peak_slot": peak_slot,
        "obv_latest": obv_latest,
        "today_volume": today_volume,
        "today_volume_ratio": today_volume_ratio,
        "disclaimer": DISCLAIMER,
    }

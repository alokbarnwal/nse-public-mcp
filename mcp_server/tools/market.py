"""get_market_overview — market-wide snapshot, no symbol param.

Two batch queries (latest 5min quote + day volume; latest two daily closes
per symbol) are fanned out in Python over ~500 stocks — cheap and avoids
N+1. Indices are best-effort: we look up a small candidate list in
stock_universe and include whichever happen to be there.
"""

from __future__ import annotations

from db.connection import fetch_all
from mcp_server.helpers import DISCLAIMER

INDEX_CANDIDATES = (
    "NIFTY50", "NIFTY 50", "NIFTY100", "NIFTY 100",
    "NIFTY500", "NIFTY 500", "^NSEI", "^CNX100", "^CNX500",
)
TOP_N = 10


def _quotes_with_day_volume() -> list[dict]:
    """One row per symbol with latest 5min close, its time, and total volume
    for that symbol's most recent trading day."""
    return fetch_all(
        """
        SELECT q.symbol,
               q.last_price,
               q.last_time,
               COALESCE(v.day_volume, 0) AS day_volume
          FROM (
                SELECT c.symbol, c.close AS last_price, c.candle_time AS last_time
                  FROM candles_5min c
                 INNER JOIN (
                        SELECT symbol, MAX(candle_time) AS mt
                          FROM candles_5min
                         GROUP BY symbol
                 ) m ON c.symbol = m.symbol AND c.candle_time = m.mt
          ) q
          LEFT JOIN (
                SELECT c.symbol, SUM(c.volume) AS day_volume
                  FROM candles_5min c
                 INNER JOIN (
                        SELECT symbol, MAX(DATE(candle_time)) AS d
                          FROM candles_5min
                         GROUP BY symbol
                 ) latest ON c.symbol = latest.symbol AND DATE(c.candle_time) = latest.d
                 GROUP BY c.symbol
          ) v ON q.symbol = v.symbol
        """
    )


def _last_two_daily_closes() -> dict[str, list[dict]]:
    """{symbol: [latest_row, prev_row]}. Window function — MySQL 8+."""
    rows = fetch_all(
        """
        SELECT symbol, candle_date, close
          FROM (
                SELECT symbol, candle_date, close,
                       ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY candle_date DESC) AS rn
                  FROM candles_daily
          ) t
         WHERE rn <= 2
         ORDER BY symbol, candle_date DESC
        """
    )
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["symbol"], []).append(r)
    return out


def _resolve_prev_close(daily_for_sym: list[dict], last_date) -> float | None:
    """Pick the right 'previous close' relative to the latest 5min date.
    If the newest daily row is for the same date, prev_close is the older one.
    """
    if not daily_for_sym:
        return None
    if last_date and daily_for_sym[0]["candle_date"] == last_date:
        return float(daily_for_sym[1]["close"]) if len(daily_for_sym) >= 2 else None
    return float(daily_for_sym[0]["close"])


def get_market_overview() -> dict:
    quote_rows = _quotes_with_day_volume()
    daily_by_sym = _last_two_daily_closes()

    enriched: list[dict] = []
    for q in quote_rows:
        sym = q["symbol"]
        last_price = float(q["last_price"]) if q["last_price"] is not None else None
        last_time = q["last_time"]
        last_date = last_time.date() if hasattr(last_time, "date") else None
        prev_close = _resolve_prev_close(daily_by_sym.get(sym, []), last_date)

        change_pct = None
        if prev_close and last_price and prev_close != 0:
            change_pct = round(((last_price - prev_close) / prev_close) * 100.0, 4)

        enriched.append({
            "symbol": sym,
            "last_price": last_price,
            "prev_close": prev_close,
            "change_pct": change_pct,
            "day_volume": int(q["day_volume"] or 0),
        })

    valid = [r for r in enriched if r["change_pct"] is not None]
    top_gainers = sorted(valid, key=lambda r: r["change_pct"], reverse=True)[:TOP_N]
    top_losers = sorted(valid, key=lambda r: r["change_pct"])[:TOP_N]
    most_active = sorted(enriched, key=lambda r: r["day_volume"], reverse=True)[:TOP_N]

    breadth = {
        "advances":  sum(1 for r in valid if r["change_pct"] > 0),
        "declines":  sum(1 for r in valid if r["change_pct"] < 0),
        "unchanged": sum(1 for r in valid if r["change_pct"] == 0),
    }

    # Indices — best effort. Skip candidates that aren't in stock_universe.
    placeholders = ",".join(["%s"] * len(INDEX_CANDIDATES))
    found = fetch_all(
        f"SELECT symbol FROM stock_universe WHERE symbol IN ({placeholders})",
        INDEX_CANDIDATES,
    )
    found_syms = {r["symbol"] for r in found}
    by_symbol = {r["symbol"]: r for r in enriched}
    indices = [
        {
            "symbol": s,
            "last_price": by_symbol[s]["last_price"],
            "prev_close": by_symbol[s]["prev_close"],
            "change_pct": by_symbol[s]["change_pct"],
        }
        for s in found_syms if s in by_symbol
    ]

    return {
        "indices": indices,
        "top_gainers": top_gainers,
        "top_losers": top_losers,
        "most_active": most_active,
        "breadth": breadth,
        "universe_size": len(enriched),
        "disclaimer": DISCLAIMER,
    }

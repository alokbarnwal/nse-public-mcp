"""Shared helpers used by the cron jobs and the backfill CLI."""

from __future__ import annotations

import datetime as _dt
import logging
from typing import Iterable

import pandas as pd

from db.connection import bulk_upsert, execute

logger = logging.getLogger(__name__)


TIMEFRAME_TABLE = {
    "daily": "candles_daily",
    "15min": "candles_15min",
    "5min":  "candles_5min",
}

TIMEFRAME_TIME_COLUMN = {
    "daily": "candle_date",
    "15min": "candle_time",
    "5min":  "candle_time",
}


def upsert_candles(symbol: str, timeframe: str, df: pd.DataFrame) -> int:
    """Upserts a normalized DataFrame (index = datetime, columns = OHLCV).

    Returns affected row count.
    """
    if df is None or df.empty:
        return 0

    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]

    rows = []
    for ts, row in df.iterrows():
        ts_value = ts.date() if timeframe == "daily" else ts.to_pydatetime()
        rows.append((
            symbol,
            ts_value,
            float(row["open"]),
            float(row["high"]),
            float(row["low"]),
            float(row["close"]),
            int(row.get("volume", 0) or 0),
        ))

    return bulk_upsert(
        table=table,
        columns=("symbol", time_col, "open", "high", "low", "close", "volume"),
        rows=rows,
        update_columns=("open", "high", "low", "close", "volume"),
    )


def write_fetch_log(*, job_type: str, timeframe: str,
                    attempted: int, succeeded: int, failed: int,
                    started_at: _dt.datetime, error_summary: str = "") -> None:
    finished_at = _dt.datetime.now()
    duration = int((finished_at - started_at).total_seconds())
    execute(
        """INSERT INTO fetch_log
           (job_type, timeframe, symbols_attempted, symbols_success,
            symbols_failed, error_summary, started_at, finished_at, duration_seconds)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (job_type, timeframe, attempted, succeeded, failed,
         error_summary[:65000], started_at, finished_at, duration),
    )


def active_symbols() -> list[tuple[str, str]]:
    """Returns ``[(symbol, yf_symbol), ...]`` from stock_universe."""
    from db.connection import fetch_all
    rows = fetch_all(
        "SELECT symbol, yf_symbol FROM stock_universe WHERE is_active = TRUE ORDER BY symbol",
        dictionary=False,
    )
    return [(r[0], r[1]) for r in rows]


def purge_older_than(table: str, time_column: str, cutoff: _dt.date | _dt.datetime) -> int:
    """Deletes rows where ``time_column`` < cutoff. Returns affected rows."""
    sql = f"DELETE FROM `{table}` WHERE `{time_column}` < %s"
    deleted = execute(sql, (cutoff,))
    logger.info("Purged %d rows from %s older than %s", deleted, table, cutoff)
    return deleted

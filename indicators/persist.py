"""DB I/O for the indicators table. All access via parameterized SQL through
``db.connection`` helpers — never opens its own cursor.
"""

from __future__ import annotations

import datetime as _dt
import logging
import math
from typing import Any

import pandas as pd

from data.updater import TIMEFRAME_TABLE, TIMEFRAME_TIME_COLUMN
from db.connection import bulk_upsert, execute, fetch_all

logger = logging.getLogger(__name__)


# Column order matches db/schema_indicators.sql (excluding id, which is auto).
_INSERT_COLUMNS = (
    "symbol", "timeframe", "candle_time",
    "ema_9", "ema_21", "ema_50", "ema_200",
    "sma_50", "sma_200",
    "rsi_14",
    "macd", "macd_signal", "macd_hist",
    "bb_upper", "bb_middle", "bb_lower",
    "adx_14", "di_plus", "di_minus",
    "stoch_k", "stoch_d",
    "atr_14",
    "obv",
    "vwap",
)

# Everything except the unique-key columns gets refreshed on duplicate.
_UPDATE_COLUMNS = tuple(c for c in _INSERT_COLUMNS if c not in ("symbol", "timeframe", "candle_time"))


def _to_decimal_or_none(value: Any) -> float | None:
    """Convert a numeric value to a plain float for DECIMAL columns, or None for NaN/missing."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if pd.isna(value):
        return None
    return float(value)


def _to_bigint_or_none(value: Any) -> int | None:
    """Convert a numeric value to int for the BIGINT obv column, or None for NaN/missing."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if pd.isna(value):
        return None
    return int(value)


def fetch_candles(symbol: str, timeframe: str, limit: int = 400) -> pd.DataFrame:
    """Read the most recent ``limit`` OHLCV candles for ``symbol`` from
    ``candles_<timeframe>``, returned ascending by time.

    Daily rows have ``candle_date`` (DATE); we normalize to DATETIME at
    midnight so compute and upsert see a uniform DATETIME index across all
    timeframes.

    Returns a DataFrame with columns ``[open, high, low, close, volume]`` and
    a tz-naive DATETIME index named ``candle_time``.
    """
    if timeframe not in TIMEFRAME_TABLE:
        raise ValueError(f"unknown timeframe: {timeframe!r}")

    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]

    rows = fetch_all(
        f"""SELECT `{time_col}` AS t, `open`, `high`, `low`, `close`, `volume`
            FROM `{table}`
            WHERE symbol = %s
            ORDER BY `{time_col}` DESC
            LIMIT %s""",
        (symbol, int(limit)),
        dictionary=True,
    )
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    rows.reverse()  # ascending

    times: list[_dt.datetime] = []
    for r in rows:
        t = r["t"]
        if isinstance(t, _dt.datetime):
            times.append(t)
        elif isinstance(t, _dt.date):
            times.append(_dt.datetime(t.year, t.month, t.day))
        else:
            times.append(pd.Timestamp(t).to_pydatetime())

    df = pd.DataFrame(
        {
            "open":   [float(r["open"])  for r in rows],
            "high":   [float(r["high"])  for r in rows],
            "low":    [float(r["low"])   for r in rows],
            "close":  [float(r["close"]) for r in rows],
            "volume": [int(r["volume"] or 0) for r in rows],
        },
        index=pd.DatetimeIndex(times, name="candle_time"),
    )
    return df


def upsert_indicators(symbol: str, timeframe: str, df: pd.DataFrame) -> int:
    """Bulk-upsert one symbol's enriched indicator DataFrame into the
    ``indicators`` table. NaN values are converted to None so mysql-connector
    doesn't choke on DECIMAL columns.
    """
    if df is None or df.empty:
        return 0

    rows: list[tuple[Any, ...]] = []
    for ts, row in df.iterrows():
        candle_time = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
        rows.append((
            symbol,
            timeframe,
            candle_time,
            _to_decimal_or_none(row.get("ema_9")),
            _to_decimal_or_none(row.get("ema_21")),
            _to_decimal_or_none(row.get("ema_50")),
            _to_decimal_or_none(row.get("ema_200")),
            _to_decimal_or_none(row.get("sma_50")),
            _to_decimal_or_none(row.get("sma_200")),
            _to_decimal_or_none(row.get("rsi_14")),
            _to_decimal_or_none(row.get("macd")),
            _to_decimal_or_none(row.get("macd_signal")),
            _to_decimal_or_none(row.get("macd_hist")),
            _to_decimal_or_none(row.get("bb_upper")),
            _to_decimal_or_none(row.get("bb_middle")),
            _to_decimal_or_none(row.get("bb_lower")),
            _to_decimal_or_none(row.get("adx_14")),
            _to_decimal_or_none(row.get("di_plus")),
            _to_decimal_or_none(row.get("di_minus")),
            _to_decimal_or_none(row.get("stoch_k")),
            _to_decimal_or_none(row.get("stoch_d")),
            _to_decimal_or_none(row.get("atr_14")),
            _to_bigint_or_none(row.get("obv")),
            _to_decimal_or_none(row.get("vwap")),
        ))

    return bulk_upsert(
        table="indicators",
        columns=_INSERT_COLUMNS,
        rows=rows,
        update_columns=_UPDATE_COLUMNS,
    )


def prune_old_indicators(symbol: str, timeframe: str, keep: int = 200) -> int:
    """Keep the newest ``keep`` indicator rows per (symbol, timeframe);
    delete the rest. MySQL forbids self-referencing the same table in a DELETE
    subquery without an outer alias wrapper.
    """
    sql = """
        DELETE FROM indicators
         WHERE symbol = %s
           AND timeframe = %s
           AND candle_time < (
                SELECT min_keep FROM (
                    SELECT MIN(candle_time) AS min_keep FROM (
                        SELECT candle_time FROM indicators
                         WHERE symbol = %s AND timeframe = %s
                         ORDER BY candle_time DESC
                         LIMIT %s
                    ) AS keep_window
                ) AS wrap
           )
    """
    return execute(sql, (symbol, timeframe, symbol, timeframe, int(keep)))


def recent_symbols(timeframe: str) -> list[str]:
    """Return symbols whose candles are newer than their indicator rows.

    Self-healing: a symbol that previously errored remains "due" until its
    indicators catch up, regardless of fetch_log state.
    """
    if timeframe not in TIMEFRAME_TABLE:
        raise ValueError(f"unknown timeframe: {timeframe!r}")

    table = TIMEFRAME_TABLE[timeframe]
    time_col = TIMEFRAME_TIME_COLUMN[timeframe]

    sql = f"""
        SELECT su.symbol
          FROM stock_universe su
          JOIN (
                SELECT symbol, MAX(`{time_col}`) AS max_candle
                  FROM `{table}`
                 GROUP BY symbol
          ) c ON c.symbol = su.symbol
          LEFT JOIN (
                SELECT symbol, MAX(candle_time) AS max_indicator
                  FROM indicators
                 WHERE timeframe = %s
                 GROUP BY symbol
          ) i ON i.symbol = su.symbol
         WHERE su.is_active = TRUE
           AND (i.max_indicator IS NULL OR c.max_candle > i.max_indicator)
         ORDER BY su.symbol
    """
    rows = fetch_all(sql, (timeframe,), dictionary=False)
    return [r[0] for r in rows]

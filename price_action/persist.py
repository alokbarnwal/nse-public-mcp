"""DB I/O for the price_action tables. All queries go through
``db.connection`` helpers so callers cannot bypass parameterization.

Three storage shapes:

1. ``support_resistance`` — DELETE-then-INSERT per (symbol, timeframe) inside
   one cursor: pivots shift day-to-day and historical clusters vary in count,
   both work cleanly under a "wipe and rewrite" model.
2. Latest-only tables (``trend_structure``, ``fibonacci_levels``,
   ``volume_profile``) — UPSERT on natural key.
3. Append-with-prune tables (``demand_supply_zones``, ``candle_patterns``,
   ``chart_patterns``, ``breakouts``, ``gaps``) — UPSERT on natural key, with
   a per-symbol prune to keep the newest N rows.
"""

from __future__ import annotations

import datetime as _dt
import logging
from typing import Any

from data.updater import TIMEFRAME_TABLE, TIMEFRAME_TIME_COLUMN
from db.connection import bulk_upsert, execute, fetch_all, get_cursor
# Reuse the NaN→None coercion from indicators (mysql-connector chokes on NaN).
from indicators.persist import _to_bigint_or_none, _to_decimal_or_none

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Generic prune
# --------------------------------------------------------------------------- #

_PRUNE_SQL_TF = """
DELETE FROM `{table}`
 WHERE symbol = %s
   AND timeframe = %s
   AND `{time_col}` < (
        SELECT min_keep FROM (
            SELECT MIN(`{time_col}`) AS min_keep FROM (
                SELECT {select_clause} FROM `{table}`
                 WHERE symbol = %s AND timeframe = %s
                 ORDER BY `{time_col}` DESC
                 LIMIT %s
            ) AS keep_window
        ) AS wrap
   )
"""


def _prune_keep_n(table: str, *, symbol: str, tf: str, time_col: str,
                  keep: int, distinct: bool = False) -> int:
    """Keep the newest ``keep`` rows (or distinct ``time_col`` values when
    ``distinct=True``) per (symbol, timeframe). MySQL forbids self-referencing
    the same table inside a DELETE subquery without an outer alias wrap, hence
    the double-nested SELECT.
    """
    select_clause = f"DISTINCT `{time_col}`" if distinct else f"`{time_col}`"
    sql = _PRUNE_SQL_TF.format(
        table=table, time_col=time_col, select_clause=select_clause,
    )
    return execute(sql, (symbol, tf, symbol, tf, int(keep)))


# --------------------------------------------------------------------------- #
# 1. support_resistance — DELETE + INSERT in one transaction
# --------------------------------------------------------------------------- #

_SR_COLUMNS = ("symbol", "timeframe", "level_type", "price",
               "strength", "last_tested", "status", "created_at")


def upsert_support_resistance(symbol: str, tf: str,
                              rows: list[dict]) -> int:
    """Replace the entire (symbol, timeframe) set in support_resistance.

    Pivots' prices shift each day and historical-level counts vary, so we
    wipe and rewrite atomically inside one cursor — ON DUPLICATE KEY UPDATE
    can't express "drop stale historical levels that didn't appear this run".
    """
    if not rows:
        return 0
    now = _dt.datetime.now()
    placeholders = ", ".join(["%s"] * len(_SR_COLUMNS))
    col_list = ", ".join(f"`{c}`" for c in _SR_COLUMNS)
    insert_sql = (f"INSERT INTO `support_resistance` ({col_list}) "
                  f"VALUES ({placeholders})")
    delete_sql = ("DELETE FROM `support_resistance` "
                  "WHERE symbol = %s AND timeframe = %s")

    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("level_type"),
            _to_decimal_or_none(r.get("price")),
            int(r.get("strength") or 0),
            r.get("last_tested"),
            r.get("status"),
            now,
        ))

    with get_cursor() as cur:
        cur.execute(delete_sql, (symbol, tf))
        cur.executemany(insert_sql, tuples)
        return len(tuples)


# --------------------------------------------------------------------------- #
# 2. demand_supply_zones — append with prune
# --------------------------------------------------------------------------- #

_ZONE_COLUMNS = ("symbol", "timeframe", "zone_type", "pattern",
                 "price_low", "price_high", "strength", "location",
                 "is_fresh", "created_at", "last_tested", "status")
_ZONE_UPDATE = ("strength", "location", "is_fresh", "last_tested", "status")


def upsert_demand_supply_zones(symbol: str, tf: str,
                               rows: list[dict]) -> int:
    if not rows:
        return 0
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("zone_type"),
            r.get("pattern"),
            _to_decimal_or_none(r.get("price_low")),
            _to_decimal_or_none(r.get("price_high")),
            int(r.get("strength") or 0),
            r.get("location"),
            bool(r.get("is_fresh", True)),
            r.get("created_at"),
            r.get("last_tested"),
            r.get("status") or "ACTIVE",
        ))
    return bulk_upsert(
        table="demand_supply_zones",
        columns=_ZONE_COLUMNS,
        rows=tuples,
        update_columns=_ZONE_UPDATE,
    )


def prune_demand_supply_zones(symbol: str, tf: str, *, keep: int = 30) -> int:
    return _prune_keep_n("demand_supply_zones", symbol=symbol, tf=tf,
                         time_col="created_at", keep=keep)


# --------------------------------------------------------------------------- #
# 3. candle_patterns — append with prune (cap on distinct candle_times)
# --------------------------------------------------------------------------- #

_CP_COLUMNS = ("symbol", "timeframe", "candle_time", "pattern_name",
               "direction", "strength", "at_zone", "volume_backed")
_CP_UPDATE = ("direction", "strength", "at_zone", "volume_backed")


def upsert_candle_patterns(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    tuples: list[tuple] = []
    for r in rows:
        strength = r.get("strength")
        tuples.append((
            symbol, tf,
            r.get("candle_time"),
            r.get("pattern_name"),
            r.get("direction"),
            int(strength) if strength is not None else None,
            bool(r.get("at_zone", False)),
            bool(r.get("volume_backed", False)),
        ))
    return bulk_upsert(
        table="candle_patterns",
        columns=_CP_COLUMNS,
        rows=tuples,
        update_columns=_CP_UPDATE,
    )


def prune_candle_patterns(symbol: str, tf: str, *, keep: int = 100) -> int:
    """Cap on *distinct* candle_times so a busy bar (multiple patterns) doesn't
    eat the whole window."""
    return _prune_keep_n("candle_patterns", symbol=symbol, tf=tf,
                         time_col="candle_time", keep=keep, distinct=True)


# --------------------------------------------------------------------------- #
# 4. chart_patterns — append with prune
# --------------------------------------------------------------------------- #

_CHART_COLUMNS = ("symbol", "timeframe", "pattern_name", "direction",
                  "start_time", "end_time", "target", "status", "confidence")
_CHART_UPDATE = ("direction", "target", "status", "confidence")


def upsert_chart_patterns(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    tuples: list[tuple] = []
    for r in rows:
        confidence = r.get("confidence")
        tuples.append((
            symbol, tf,
            r.get("pattern_name"),
            r.get("direction"),
            r.get("start_time"),
            r.get("end_time"),
            _to_decimal_or_none(r.get("target")),
            r.get("status") or "PENDING",
            int(confidence) if confidence is not None else None,
        ))
    return bulk_upsert(
        table="chart_patterns",
        columns=_CHART_COLUMNS,
        rows=tuples,
        update_columns=_CHART_UPDATE,
    )


def prune_chart_patterns(symbol: str, tf: str, *, keep: int = 20) -> int:
    return _prune_keep_n("chart_patterns", symbol=symbol, tf=tf,
                         time_col="end_time", keep=keep)


# --------------------------------------------------------------------------- #
# 5. fibonacci_levels — latest-only UPSERT (one row per direction)
# --------------------------------------------------------------------------- #

_FIB_COLUMNS = ("symbol", "timeframe", "direction",
                "swing_high", "swing_low", "swing_high_time", "swing_low_time",
                "level_236", "level_382", "level_500", "level_618", "level_786",
                "calculated_at")
_FIB_UPDATE = tuple(c for c in _FIB_COLUMNS
                    if c not in ("symbol", "timeframe", "direction"))


def upsert_fibonacci_levels(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    now = _dt.datetime.now()
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("direction"),
            _to_decimal_or_none(r.get("swing_high")),
            _to_decimal_or_none(r.get("swing_low")),
            r.get("swing_high_time"),
            r.get("swing_low_time"),
            _to_decimal_or_none(r.get("level_236")),
            _to_decimal_or_none(r.get("level_382")),
            _to_decimal_or_none(r.get("level_500")),
            _to_decimal_or_none(r.get("level_618")),
            _to_decimal_or_none(r.get("level_786")),
            now,
        ))
    return bulk_upsert(
        table="fibonacci_levels",
        columns=_FIB_COLUMNS,
        rows=tuples,
        update_columns=_FIB_UPDATE,
    )


# --------------------------------------------------------------------------- #
# 6. trend_structure — latest-only UPSERT
# --------------------------------------------------------------------------- #

_TREND_COLUMNS = ("symbol", "timeframe", "structure",
                  "last_swing_type", "last_swing_price", "last_swing_time",
                  "calculated_at")
_TREND_UPDATE = ("structure", "last_swing_type", "last_swing_price",
                 "last_swing_time", "calculated_at")


def upsert_trend_structure(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    now = _dt.datetime.now()
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("structure"),
            r.get("last_swing_type"),
            _to_decimal_or_none(r.get("last_swing_price")),
            r.get("last_swing_time"),
            now,
        ))
    return bulk_upsert(
        table="trend_structure",
        columns=_TREND_COLUMNS,
        rows=tuples,
        update_columns=_TREND_UPDATE,
    )


# --------------------------------------------------------------------------- #
# 7. breakouts — append with prune
# --------------------------------------------------------------------------- #

_BO_COLUMNS = ("symbol", "timeframe", "breakout_type",
               "level_broken", "breakout_price", "breakout_time",
               "volume_ratio", "status")
_BO_UPDATE = ("breakout_price", "volume_ratio", "status")


def upsert_breakouts(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("breakout_type"),
            _to_decimal_or_none(r.get("level_broken")),
            _to_decimal_or_none(r.get("breakout_price")),
            r.get("breakout_time"),
            _to_decimal_or_none(r.get("volume_ratio")),
            r.get("status") or "ACTIVE",
        ))
    return bulk_upsert(
        table="breakouts",
        columns=_BO_COLUMNS,
        rows=tuples,
        update_columns=_BO_UPDATE,
    )


def prune_breakouts(symbol: str, tf: str, *, keep: int = 30) -> int:
    return _prune_keep_n("breakouts", symbol=symbol, tf=tf,
                         time_col="breakout_time", keep=keep)


# --------------------------------------------------------------------------- #
# 8. gaps — tf-agnostic, append with prune
# --------------------------------------------------------------------------- #

_GAP_COLUMNS = ("symbol", "gap_date", "gap_type",
                "gap_low", "gap_high", "prev_close", "status")
_GAP_UPDATE = ("gap_type", "gap_low", "gap_high", "prev_close", "status")


def upsert_gaps(symbol: str, rows: list[dict]) -> int:
    """Tf-agnostic: gaps are inherently a daily-only concept."""
    if not rows:
        return 0
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol,
            r.get("gap_date"),
            r.get("gap_type"),
            _to_decimal_or_none(r.get("gap_low")),
            _to_decimal_or_none(r.get("gap_high")),
            _to_decimal_or_none(r.get("prev_close")),
            r.get("status") or "OPEN",
        ))
    return bulk_upsert(
        table="gaps",
        columns=_GAP_COLUMNS,
        rows=tuples,
        update_columns=_GAP_UPDATE,
    )


_PRUNE_GAPS_SQL = """
DELETE FROM `gaps`
 WHERE symbol = %s
   AND `gap_date` < (
        SELECT min_keep FROM (
            SELECT MIN(`gap_date`) AS min_keep FROM (
                SELECT `gap_date` FROM `gaps`
                 WHERE symbol = %s
                 ORDER BY `gap_date` DESC
                 LIMIT %s
            ) AS keep_window
        ) AS wrap
   )
"""


def prune_gaps(symbol: str, *, keep: int = 60) -> int:
    return execute(_PRUNE_GAPS_SQL, (symbol, symbol, int(keep)))


# --------------------------------------------------------------------------- #
# 9. volume_profile — latest-only UPSERT
# --------------------------------------------------------------------------- #

_VP_COLUMNS = ("symbol", "timeframe", "time_slot",
               "avg_volume", "percentile_rank", "calculated_at")
_VP_UPDATE = ("avg_volume", "percentile_rank", "calculated_at")


def upsert_volume_profile(symbol: str, tf: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    now = _dt.datetime.now()
    tuples: list[tuple] = []
    for r in rows:
        tuples.append((
            symbol, tf,
            r.get("time_slot"),
            _to_bigint_or_none(r.get("avg_volume")),
            _to_decimal_or_none(r.get("percentile_rank")),
            now,
        ))
    return bulk_upsert(
        table="volume_profile",
        columns=_VP_COLUMNS,
        rows=tuples,
        update_columns=_VP_UPDATE,
    )


# --------------------------------------------------------------------------- #
# Incremental selection for the price-action crons
# --------------------------------------------------------------------------- #

def due_symbols(timeframe: str) -> list[str]:
    """Return active symbols whose candles are newer than their last
    price-action run for ``timeframe``.

    ``trend_structure`` is written for every symbol on every successful run,
    so its ``calculated_at`` is the price-action watermark. A symbol with no
    ``trend_structure`` row is always due, so a failed run heals itself.

    This replaces ``indicators.persist.recent_symbols`` for price action.
    That helper compares candles with *indicator* rows. The indicator cron
    runs five minutes before the price-action cron and catches indicators
    up first, so it returned an empty list and price action never ran.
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
                SELECT symbol, MAX(calculated_at) AS last_run
                  FROM trend_structure
                 WHERE timeframe = %s
                 GROUP BY symbol
          ) p ON p.symbol = su.symbol
         WHERE su.is_active = TRUE
           AND (p.last_run IS NULL OR c.max_candle > p.last_run)
         ORDER BY su.symbol
    """
    rows = fetch_all(sql, (timeframe,), dictionary=False)
    return [r[0] for r in rows]

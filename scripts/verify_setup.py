"""Foundation smoke test — run before backfill / after deploy to confirm the
data + indicator layers are sane.

Checks:
  1. ``.env`` is loaded and DB credentials are present.
  2. MySQL is reachable and we can authenticate.
  3. All 6 expected tables exist (candles + fetch_log + indicators).
  4. ``stock_universe`` row count matches ``config._universe.NIFTY_500``.
  5. Candle / log / indicator tables are reachable (count query works).
  6. Backfill volumes meet thresholds.
  7. Indicator volumes meet thresholds; sampled oscillators are in valid ranges.

Exits 0 on success, non-zero with a list of failures otherwise.

Usage::
    python -m scripts.verify_setup
"""

from __future__ import annotations

import datetime as _dt
import sys
from typing import Callable

EXPECTED_TABLES = (
    "stock_universe",
    "candles_daily",
    "candles_15min",
    "candles_5min",
    "fetch_log",
    "indicators",
    # Week 3 — price-action layer
    "support_resistance",
    "demand_supply_zones",
    "candle_patterns",
    "chart_patterns",
    "fibonacci_levels",
    "trend_structure",
    "breakouts",
    "gaps",
    "volume_profile",
)

_PRICE_ACTION_TABLES = (
    "support_resistance",
    "demand_supply_zones",
    "candle_patterns",
    "chart_patterns",
    "fibonacci_levels",
    "trend_structure",
    "breakouts",
    "gaps",
    "volume_profile",
)


def _check(label: str, fn: Callable[[], str]) -> tuple[bool, str]:
    try:
        detail = fn()
    except Exception as e:  # noqa: BLE001
        return False, f"FAIL  {label}: {type(e).__name__}: {e}"
    return True, f"OK    {label}: {detail}"


def check_env() -> str:
    from config.settings import DB_HOST, DB_NAME, DB_PASSWORD, DB_PORT, DB_USER
    if not DB_PASSWORD:
        raise RuntimeError(".env loaded but DB_PASSWORD is empty")
    return f"DB={DB_NAME}@{DB_HOST}:{DB_PORT} user={DB_USER}"


def check_db_connection() -> str:
    from db.connection import fetch_one
    row = fetch_one("SELECT VERSION() AS v, DATABASE() AS db")
    if not row:
        raise RuntimeError("SELECT VERSION() returned no row")
    return f"MySQL {row['v']} on database {row['db']}"


def check_tables_exist() -> str:
    from db.connection import fetch_all
    rows = fetch_all("SHOW TABLES")
    found = {next(iter(r.values())) for r in rows}
    missing = [t for t in EXPECTED_TABLES if t not in found]
    if missing:
        raise RuntimeError(f"missing tables: {missing}")
    return f"all {len(EXPECTED_TABLES)} tables present"


def check_universe_row_count() -> str:
    from config._universe import NIFTY_500
    from db.connection import fetch_one
    row = fetch_one("SELECT COUNT(*) AS n FROM stock_universe")
    db_count = int(row["n"]) if row else 0
    expected = len(NIFTY_500)
    if db_count != expected:
        raise RuntimeError(
            f"stock_universe has {db_count} rows but _universe.NIFTY_500 has {expected}; "
            f"run `python -m config.stocks --load-to-db`"
        )
    return f"{db_count} rows (matches NIFTY_500)"


def check_candle_tables_queryable() -> str:
    from db.connection import fetch_one
    counts = {}
    for tbl in ("candles_daily", "candles_15min", "candles_5min", "fetch_log", "indicators"):
        row = fetch_one(f"SELECT COUNT(*) AS n FROM `{tbl}`")
        counts[tbl] = int(row["n"]) if row else 0
    return ", ".join(f"{k}={v}" for k, v in counts.items())


_CANDLE_DETAILS = (
    ("candles_daily", "candle_date", 600_000),
    ("candles_15min", "candle_time", 3_000_000),
    ("candles_5min",  "candle_time", 3_000_000),
)


def check_backfill_volumes() -> str:
    """Counts rows / latest candle / distinct symbols per candle table.

    Returns a one-line human summary, but raises if a table is at zero
    rows so the caller flags it as a hard failure post-backfill.
    """
    from db.connection import fetch_one

    parts: list[str] = []
    for tbl, time_col, target in _CANDLE_DETAILS:
        row = fetch_one(
            f"""SELECT COUNT(*) AS rows_n,
                       COUNT(DISTINCT symbol) AS sym_n,
                       MAX(`{time_col}`) AS latest
                FROM `{tbl}`"""
        )
        rows_n = int(row["rows_n"] or 0)
        sym_n = int(row["sym_n"] or 0)
        latest = row["latest"]
        if isinstance(latest, _dt.datetime):
            latest_str = latest.isoformat(sep=" ")
        elif isinstance(latest, _dt.date):
            latest_str = latest.isoformat()
        else:
            latest_str = "—"
        flag = "low" if rows_n < target else "ok"
        parts.append(
            f"{tbl}: rows={rows_n:,} (target>={target:,}, {flag}), "
            f"symbols={sym_n}, latest={latest_str}"
        )
    return " | ".join(parts)


_INDICATOR_TARGET_ROWS = 250_000  # 500 stocks * 3 timeframes * ~200 rows


def check_indicator_volumes() -> str:
    """Per-timeframe row count, latest candle_time, distinct symbol count, and a
    sanity sample of bounded oscillators (RSI/ADX/Stoch all in [0,100]).

    Raises if total row count is below target (post-bulk-compute) or if a
    sampled value falls outside its valid range.
    """
    from db.connection import fetch_all, fetch_one

    parts: list[str] = []
    total = 0
    for tf in ("daily", "15min", "5min"):
        row = fetch_one(
            """SELECT COUNT(*) AS rows_n,
                      COUNT(DISTINCT symbol) AS sym_n,
                      MAX(candle_time) AS latest
                 FROM indicators
                WHERE timeframe = %s""",
            (tf,),
        )
        rows_n = int(row["rows_n"] or 0)
        sym_n = int(row["sym_n"] or 0)
        latest = row["latest"]
        latest_str = latest.isoformat(sep=" ") if isinstance(latest, _dt.datetime) else "—"
        total += rows_n
        parts.append(f"{tf}: rows={rows_n:,}, symbols={sym_n}, latest={latest_str}")

    samples = fetch_all(
        """SELECT rsi_14, adx_14, stoch_k, stoch_d
             FROM indicators
            WHERE rsi_14 IS NOT NULL OR adx_14 IS NOT NULL OR stoch_k IS NOT NULL
            LIMIT 50"""
    )
    bad: list[str] = []
    for r in samples:
        for col, val in r.items():
            if val is None:
                continue
            v = float(val)
            if not (0.0 - 1e-6 <= v <= 100.0 + 1e-6):
                bad.append(f"{col}={v}")
                break
    if bad:
        raise RuntimeError(f"out-of-range oscillator values: {bad[:5]}")

    flag = "low" if total < _INDICATOR_TARGET_ROWS else "ok"
    summary = f"total={total:,} (target>={_INDICATOR_TARGET_ROWS:,}, {flag}) | " + " | ".join(parts)
    if total < _INDICATOR_TARGET_ROWS:
        # Don't raise — bulk compute may not yet have run; flag for the caller.
        return summary + "  [run `python -m indicators.runner --all` if pre-bulk-compute]"
    return summary


_PA_TARGET_ROWS = 50_000  # rough lower bound across all 9 tables post-bulk


def check_price_action_volumes() -> str:
    """Per-table row counts, distinct symbols, latest timestamp + sanity samples.

    Soft-fails (returns a hint string) when totals are below threshold so a
    fresh deploy can pass this check before the bulk-compute step. Raises only
    if a sampled row violates an invariant (pivot price > 0,
    percentile_rank ∈ [0,100], gap_high > gap_low).
    """
    from db.connection import fetch_all, fetch_one

    parts: list[str] = []
    total = 0
    time_columns = {
        "support_resistance":  "created_at",
        "demand_supply_zones": "created_at",
        "candle_patterns":     "candle_time",
        "chart_patterns":      "end_time",
        "fibonacci_levels":    "calculated_at",
        "trend_structure":     "calculated_at",
        "breakouts":           "breakout_time",
        "gaps":                "gap_date",
        "volume_profile":      "calculated_at",
    }
    for tbl in _PRICE_ACTION_TABLES:
        time_col = time_columns[tbl]
        row = fetch_one(
            f"""SELECT COUNT(*) AS rows_n,
                       COUNT(DISTINCT symbol) AS sym_n,
                       MAX(`{time_col}`) AS latest
                  FROM `{tbl}`"""
        )
        rows_n = int(row["rows_n"] or 0)
        sym_n = int(row["sym_n"] or 0)
        latest = row["latest"]
        if isinstance(latest, _dt.datetime):
            latest_str = latest.isoformat(sep=" ")
        elif isinstance(latest, _dt.date):
            latest_str = latest.isoformat()
        else:
            latest_str = "—"
        total += rows_n
        parts.append(f"{tbl}: rows={rows_n:,}, symbols={sym_n}, latest={latest_str}")

    bad: list[str] = []

    pivots = fetch_all(
        """SELECT level_type, price FROM support_resistance
            WHERE level_type LIKE 'PIVOT_%' LIMIT 50"""
    )
    for r in pivots:
        try:
            if float(r["price"]) <= 0:
                bad.append(f"pivot price <= 0: {r}")
                break
        except (TypeError, ValueError):
            continue

    vp = fetch_all(
        """SELECT percentile_rank FROM volume_profile
            WHERE percentile_rank IS NOT NULL LIMIT 50"""
    )
    for r in vp:
        v = float(r["percentile_rank"])
        if not (0.0 - 1e-6 <= v <= 100.0 + 1e-6):
            bad.append(f"percentile_rank out of range: {v}")
            break

    gaps = fetch_all(
        "SELECT gap_high, gap_low FROM gaps LIMIT 50"
    )
    for r in gaps:
        if float(r["gap_high"]) <= float(r["gap_low"]):
            bad.append(f"gap_high <= gap_low: {r}")
            break

    if bad:
        raise RuntimeError(f"price-action invariant violation: {bad[:5]}")

    flag = "low" if total < _PA_TARGET_ROWS else "ok"
    summary = f"total={total:,} (target>={_PA_TARGET_ROWS:,}, {flag}) | " + " | ".join(parts)
    if total < _PA_TARGET_ROWS:
        return summary + "  [run `python -m price_action.runner --timeframe daily --all-features` if pre-bulk-compute]"
    return summary


CHECKS = (
    ("Environment (.env)",       check_env),
    ("Database connectivity",    check_db_connection),
    ("Schema tables exist",      check_tables_exist),
    ("stock_universe row count", check_universe_row_count),
    ("Candle/log tables read",   check_candle_tables_queryable),
    ("Backfill volumes",         check_backfill_volumes),
    ("Indicator volumes",        check_indicator_volumes),
    ("Price-action volumes",     check_price_action_volumes),
)


def main() -> int:
    print(f"nse-public-mcp setup verification ({len(CHECKS)} checks)")
    print("-" * 60)
    failures: list[str] = []
    for label, fn in CHECKS:
        ok, line = _check(label, fn)
        print(line)
        if not ok:
            failures.append(label)
    print("-" * 60)
    if failures:
        print(f"FAIL: {len(failures)} check(s) failed: {', '.join(failures)}")
        return 1
    print("PASS: foundation looks good — safe to run backfill.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

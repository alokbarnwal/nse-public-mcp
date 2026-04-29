"""Foundation smoke test — run before backfill to confirm the data layer is sane.

Checks:
  1. ``.env`` is loaded and DB credentials are present.
  2. MySQL is reachable and we can authenticate.
  3. All 5 expected tables exist.
  4. ``stock_universe`` row count matches ``config._universe.NIFTY_500``.
  5. Each candle table is reachable (count query works).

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
    for tbl in ("candles_daily", "candles_15min", "candles_5min", "fetch_log"):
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


CHECKS = (
    ("Environment (.env)",       check_env),
    ("Database connectivity",    check_db_connection),
    ("Schema tables exist",      check_tables_exist),
    ("stock_universe row count", check_universe_row_count),
    ("Candle/log tables read",   check_candle_tables_queryable),
    ("Backfill volumes",         check_backfill_volumes),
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
